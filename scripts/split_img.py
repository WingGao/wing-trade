#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "pillow>=10.0",
# ]
# ///
"""个股买卖详情长图重叠切割脚本。

将长图按指定切片高度与重叠高度进行纵向重叠切割，输出为多个小图，
便于后续交给 AI 进行逐片识别并去重合并。

示例：
    # 默认处理 scripts/input_imgs 目录下的所有图片
    uv run scripts/split_img.py

    # 处理单张图片：股票A.png -> 同目录下的 split-股票A/1.png, 2.png, ...
    uv run scripts/split_img.py scripts/input_imgs/股票A.png

    # 自定义切片高度、重叠高度与输出目录
    uv run scripts/split_img.py scripts/input_imgs/股票A.png --slice-height 1800 --overlap 300
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from PIL import Image, ImageOps

# 支持自动扫描处理的图片扩展名
SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
)

# 输出目录前缀
OUTPUT_DIR_PREFIX = "split-"

# 默认输入目录（与当前脚本同级的 input_imgs）
DEFAULT_INPUT_DIR = Path(__file__).resolve().parent / "input_imgs"


def build_parser() -> argparse.ArgumentParser:
    """构建命令行参数解析器。"""
    parser = argparse.ArgumentParser(
        description="将个股买卖详情长图按重叠方式纵向切割为多张小图（仅做图片切割）。",
    )
    parser.add_argument(
        "inputs",
        nargs="*",
        type=Path,
        help="待切割的图片路径或包含图片的目录，可传多个；不传时默认处理 scripts/input_imgs。",
    )
    parser.add_argument(
        "-H",
        "--slice-height",
        type=int,
        default=1600,
        help="每张切片的最大高度（像素），默认 1600。",
    )
    parser.add_argument(
        "-o",
        "--overlap",
        type=int,
        default=240,
        help="相邻两张切片的重叠高度（像素），用于避免单条买卖记录被截断，默认 240。",
    )
    parser.add_argument(
        "--header-height",
        type=int,
        default=0,
        help="可选：保留顶部表头高度（像素）并拼接到第 2 张及后续切片顶部，默认 0（不拼接）。",
    )
    parser.add_argument(
        "-d",
        "--output-dir",
        type=Path,
        default=None,
        help="可选：统一输出根目录；不传时默认在原图同目录下生成 split-<图片名>/。",
    )
    parser.add_argument(
        "-f",
        "--format",
        dest="output_format",
        choices=("png", "jpg", "webp"),
        default="png",
        help="输出图片格式，默认 png（无损，更利于文字与数字识别）。",
    )
    parser.add_argument(
        "--quality",
        type=int,
        default=95,
        help="jpg/webp 输出质量（1-100），默认 95。",
    )
    return parser


def validate_args(args: argparse.Namespace) -> None:
    """校验切割参数的合法性。"""
    if args.slice_height <= 0:
        raise ValueError(f"slice-height 必须大于 0，当前为 {args.slice_height}")
    if args.overlap < 0:
        raise ValueError(f"overlap 不能小于 0，当前为 {args.overlap}")
    if args.overlap >= args.slice_height:
        raise ValueError(
            f"overlap ({args.overlap}) 必须小于 slice-height ({args.slice_height})"
        )
    if args.header_height < 0:
        raise ValueError(f"header-height 不能小于 0，当前为 {args.header_height}")
    if args.header_height >= args.slice_height:
        raise ValueError(
            f"header-height ({args.header_height}) 必须小于 slice-height ({args.slice_height})"
        )
    if not (1 <= args.quality <= 100):
        raise ValueError(f"quality 必须在 1-100 之间，当前为 {args.quality}")


def collect_image_paths(inputs: Sequence[Path]) -> list[Path]:
    """收集所有待处理的图片文件路径（支持单个文件与目录）。"""
    targets = list(inputs) if inputs else [DEFAULT_INPUT_DIR]
    result: list[Path] = []
    seen: set[Path] = set()

    for target in targets:
        resolved = target.resolve()
        if not resolved.exists():
            raise FileNotFoundError(f"输入路径不存在：{target}")

        if resolved.is_file():
            if resolved.suffix.lower() not in SUPPORTED_EXTENSIONS:
                raise ValueError(f"不支持的图片格式：{target}")
            if resolved not in seen:
                seen.add(resolved)
                result.append(resolved)
        elif resolved.is_dir():
            for child in sorted(resolved.iterdir()):
                if (
                    child.is_file()
                    and child.suffix.lower() in SUPPORTED_EXTENSIONS
                    and child not in seen
                ):
                    seen.add(child)
                    result.append(child)
        else:
            raise ValueError(f"无效的输入路径：{target}")

    return result


def compute_slice_ranges(
    image_height: int,
    slice_height: int,
    overlap: int,
    start_y: int = 0,
) -> list[tuple[int, int]]:
    """计算纵向重叠切割的 (top, bottom) 像素区间列表。"""
    if image_height <= 0:
        raise ValueError(f"图片高度必须大于 0，当前为 {image_height}")
    if start_y >= image_height:
        return [(0, image_height)]

    effective_height = image_height - start_y
    if effective_height <= slice_height:
        return [(start_y, image_height)]

    step = slice_height - overlap
    ranges: list[tuple[int, int]] = []
    top = start_y

    while top < image_height:
        bottom = min(top + slice_height, image_height)
        ranges.append((top, bottom))
        if bottom >= image_height:
            break
        top += step

    return ranges


def clean_old_slices(output_dir: Path) -> None:
    """清理目标输出目录中历史生成的数字命名切片文件，避免残留旧切片。"""
    if not output_dir.exists():
        return
    for item in output_dir.iterdir():
        if (
            item.is_file()
            and item.stem.isdigit()
            and item.suffix.lower() in SUPPORTED_EXTENSIONS
        ):
            item.unlink()


def save_slice_image(
    image: Image.Image,
    destination: Path,
    output_format: str,
    quality: int,
) -> None:
    """按指定格式保存单张切片图片。"""
    if output_format == "jpg":
        image.convert("RGB").save(destination, format="JPEG", quality=quality)
    elif output_format == "webp":
        image.save(destination, format="WEBP", quality=quality)
    else:
        image.save(destination, format="PNG")


def merge_header_and_body(header: Image.Image, body: Image.Image) -> Image.Image:
    """将固定表头区域纵向拼接到切片顶部。"""
    canvas = Image.new(body.mode, (body.width, header.height + body.height))
    canvas.paste(header, (0, 0))
    canvas.paste(body, (0, header.height))
    return canvas


def split_single_image(
    image_path: Path,
    slice_height: int,
    overlap: int,
    header_height: int = 0,
    output_root: Path | None = None,
    output_format: str = "png",
    quality: int = 95,
) -> tuple[Path, list[Path]]:
    """将单张长图重叠切割为多张小图并保存到 split-<图片名>/ 目录。"""
    base_dir = output_root.resolve() if output_root is not None else image_path.parent
    target_dir = base_dir / f"{OUTPUT_DIR_PREFIX}{image_path.stem}"
    target_dir.mkdir(parents=True, exist_ok=True)
    clean_old_slices(target_dir)

    saved_files: list[Path] = []
    with Image.open(image_path) as raw_img:
        img = ImageOps.exif_transpose(raw_img)
        width, height = img.size

        effective_header = header_height if 0 < header_height < height else 0
        if effective_header > 0:
            header_crop = img.crop((0, 0, width, effective_header))
            body_slice_height = slice_height - effective_header
            effective_overlap = min(overlap, body_slice_height - 1)
            ranges = compute_slice_ranges(
                image_height=height,
                slice_height=body_slice_height,
                overlap=effective_overlap,
                start_y=effective_header,
            )
            for idx, (top, bottom) in enumerate(ranges, start=1):
                body_crop = img.crop((0, top, width, bottom))
                piece = merge_header_and_body(header_crop, body_crop)
                out_file = target_dir / f"{idx}.{output_format}"
                save_slice_image(piece, out_file, output_format, quality)
                saved_files.append(out_file)
        else:
            ranges = compute_slice_ranges(
                image_height=height,
                slice_height=slice_height,
                overlap=overlap,
            )
            for idx, (top, bottom) in enumerate(ranges, start=1):
                piece = img.crop((0, top, width, bottom))
                out_file = target_dir / f"{idx}.{output_format}"
                save_slice_image(piece, out_file, output_format, quality)
                saved_files.append(out_file)

    return target_dir, saved_files


def main(argv: Sequence[str] | None = None) -> int:
    """脚本入口：解析参数并批量执行长图重叠切割。"""
    parser = build_parser()
    args = parser.parse_args(argv)
    validate_args(args)

    image_paths = collect_image_paths(args.inputs)
    if not image_paths:
        print("未找到可处理的图片文件。")
        return 0

    for image_path in image_paths:
        target_dir, saved_files = split_single_image(
            image_path=image_path,
            slice_height=args.slice_height,
            overlap=args.overlap,
            header_height=args.header_height,
            output_root=args.output_dir,
            output_format=args.output_format,
            quality=args.quality,
        )
        print(f"{image_path.name} -> {target_dir} ({len(saved_files)} 张切片)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
"""
no-trellis: 
scripts/input_imgs/split-xxx 识别这里的图片，并整理为 csv: 成交时间,买卖方向,成交价格,成交数量,备注
并在目录里保存为同股票名的csv文件, 确保持仓数正确
"""
