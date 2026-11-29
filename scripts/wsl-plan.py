#!/usr/bin/env python3
"""从上游 docker-images 的清单解析「WSL 基础镜像」的构建计划。

本仓库是 docker-images 的直接下游：底座版本、架构、平台串全部来自
`base-images.json`，不在仓库里写死 `alpine:latest` 这类东西——否则上游换套件时
这里会悄悄落后一个版本。

用法：
  python3 scripts/wsl-plan.py --manifest base-images.json            # 全部已接管发行版
  python3 scripts/wsl-plan.py --manifest base-images.json --distro alpine --suite 3.24.4
  python3 scripts/wsl-plan.py --manifest base-images.json --json     # 给 Actions 用

规则：
- 只处理仓库里确实存在 `wsl-base/Dockerfile.<distro>` 的发行版；
- 底座变体取 minirootfs（apk 族）或 rootfs（deb 族）——WSL 要的是一个能 chroot 的根；
- 套件留空时用清单里的 `latest` 别名，没有别名且只有一个候选时才自动选；
- 架构默认 amd64 + arm64（Windows 上真正会用到的那两个），可用 --arch 覆盖。
"""

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_ARCHES = ("amd64", "arm64")
BASE_VARIANTS = ("minirootfs", "rootfs")
DEFAULT_MAX_JOBS = 20


def die(message):
    print("ERROR: %s" % message, file=sys.stderr)
    sys.exit(1)


def load(path):
    if not path:
        die("缺 --manifest（上游 base-images.json）")
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except OSError as exc:
        die("读不了清单 %s：%s" % (path, exc))
    except ValueError as exc:
        die("清单不是 JSON：%s" % exc)


def tokens(value):
    return [item for item in (value or "").replace(",", " ").split() if item]


def adopted(root):
    """仓库里已经接管了哪些发行版（以 wsl-base/Dockerfile.<distro> 为准）。"""
    folder = os.path.join(root, "wsl-base")
    names = []
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        if name.startswith("Dockerfile."):
            names.append(name.split(".", 1)[1])
    return names


def platform_for(target, arch):
    return (target.get("platforms") or {}).get(arch) or "linux/%s" % arch


def pick_suite(candidates, wanted, latest, distro):
    if wanted:
        kept = [item for item in candidates
                if item["suite"] in wanted or item["suite"] in (item.get("tags") or [])]
        if kept:
            return kept[0]
        die("%s 在清单里没有这些套件：%s（可选 %s）"
            % (distro, " ".join(wanted),
               " ".join(sorted({item["suite"] for item in candidates}))))
    aliased = [item for item in candidates
               if "%s:%s" % (distro, item["suite"]) in latest]
    if len(aliased) == 1:
        return aliased[0]
    if len(candidates) == 1:
        return candidates[0]
    die("%s 有 %d 个候选套件（%s），请用 --suite 指定；或在上游给它打 latest 别名"
        % (distro, len(candidates),
           " ".join(sorted(item["suite"] for item in candidates))))


def resolve_arches(target, wanted):
    arches = list(target.get("arches") or [])
    if not wanted:
        # 默认按平台串挑，别按架构名：alpine 叫 x86_64/aarch64，debian 叫 amd64/arm64
        wanted_platforms = ["linux/amd64", "linux/arm64"]
        kept = [arch for arch in arches if platform_for(target, arch) in wanted_platforms]
        return kept or arches[:1]
    kept = []
    for token in wanted:
        if token in arches:
            kept.append(token)
            continue
        matched = [arch for arch in arches if platform_for(target, arch) == token]
        if len(matched) == 1:
            kept.append(matched[0])
        else:
            die("%s:%s 没有架构 %s（可选 %s）"
                % (target["distro"], target["suite"], token, " ".join(arches)))
    return [arch for arch in arches if arch in kept]


def main(argv):
    parser = argparse.ArgumentParser(description="解析 WSL 基础镜像的构建计划")
    parser.add_argument("--manifest", default="", help="上游 base-images.json")
    parser.add_argument("--root", default=ROOT, help="仓库根（默认脚本所在仓库）")
    parser.add_argument("--distro", default="", help="发行版，逗号/空格分隔；留空=已接管的全部")
    parser.add_argument("--suite", default="", help="套件/版本或清单别名；留空=latest 别名")
    parser.add_argument("--arch", default="", help="架构或平台串；留空=amd64,arm64")
    parser.add_argument("--json", action="store_true", help="输出 Actions 矩阵 JSON")
    parser.add_argument("--list", action="store_true", help="只打印能构建的条目后退出")
    parser.add_argument("--max-jobs", type=int, default=DEFAULT_MAX_JOBS,
                        help="护栏：条目数超过该值直接失败（默认 %d）" % DEFAULT_MAX_JOBS)
    args = parser.parse_args(argv)

    manifest = load(args.manifest)
    targets = manifest.get("targets") or []
    latest = set((manifest.get("aliases") or {}).get("latest") or [])

    have = adopted(args.root)
    wanted = tokens(args.distro) or have
    unknown = [name for name in wanted if name not in have]
    if unknown:
        die("仓库里没有 %s 的 Dockerfile（可用 %s）"
            % (" ".join(unknown), " ".join(have) or "无"))

    entries = []
    for distro in wanted:
        candidates = [item for item in targets
                      if item.get("distro") == distro
                      and item.get("variant") in BASE_VARIANTS]
        if not candidates:
            die("清单里没有 %s 的可用底座（变体 %s）" % (distro, "/".join(BASE_VARIANTS)))
        target = pick_suite(candidates, tokens(args.suite), latest, distro)
        arches = resolve_arches(target, tokens(args.arch))
        platforms = [platform_for(target, arch) for arch in arches]
        entries.append({
            "distro": distro,
            "suite": target["suite"],
            "base_image": target["image"],
            "arches": " ".join(arches),
            "platforms": " ".join(platforms),
            # build-push-action 只认逗号分隔，人看的表格仍用空格
            "platform_csv": ",".join(platforms),
            "dockerfile": "wsl-base/Dockerfile.%s" % distro,
            "tag": "ghcr.io/%s/wsl:%s" % (os.environ.get("IMAGE_OWNER", "yingquelou"), distro),
        })

    if len(entries) > args.max_jobs:
        die("计划有 %d 个条目，超过护栏 %d；收窄 --distro/--arch 或显式提高 --max-jobs"
            % (len(entries), args.max_jobs))

    if args.list:
        for item in entries:
            print("%-8s %-10s %-24s %s" % (item["distro"], item["suite"],
                                           item["platforms"], item["base_image"]))
        return 0

    if args.json:
        print(json.dumps({"include": entries}, ensure_ascii=False, indent=2))
    else:
        print("WSL 基础镜像构建计划（底座来自上游清单）")
        print("  清单：%s（%d 个目标，生成于 %s）"
              % (args.manifest, len(targets), manifest.get("generated", "?")))
        for item in entries:
            print("  %-8s %-10s %-30s %s"
                  % (item["distro"], item["suite"], item["platforms"], item["base_image"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
