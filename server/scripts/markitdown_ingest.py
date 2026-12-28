#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""markitdown_ingest.py - 本地文档 -> Markdown（microsoft/markitdown，MIT）。

用法：
  python scripts\\markitdown_ingest.py <file>
  python scripts\\markitdown_ingest.py <file> --out DIR
  python scripts\\markitdown_ingest.py <file> --out DIR --force
  python scripts\\markitdown_ingest.py <file> --root DIR --max-mb 20

行为：
  * 只接受本地普通文件：拒绝 URL/file: 等 URI、拒绝 UNC 网络路径、拒绝含 '..' 的路径、
    拒绝目录/空文件/超过 --max-mb（默认 50MB）的文件；--root 可再加一层目录围栏。
  * 不给 --out 时把 Markdown（UTF-8，LF）写到 stdout；日志只走 stderr，绝不混进 stdout。
  * 给 --out DIR 时写到 DIR/<stem>.md；stdout 只打印一行 ok 摘要（路径/字符数/字节数）。
  * 默认不覆盖已有输出（O_EXCL 保证并发下也不覆盖）；--force 才覆盖，
    用临时文件 + os.replace 原子替换。
  * 只调用 markitdown 内置转换器（enable_plugins=False）：不加载第三方插件、不抓 URL。
  * 日志永远不包含文档正文；转换异常只报异常类型名。

退出码：
  0 成功；2 参数用法错误；3 输入被拒；4 转换失败或结果为空；
  5 输出已存在且未给 --force；6 写出失败（--out 不是目录/不可写等）。
"""
from __future__ import annotations

import argparse
import contextlib
import os
import re
import sys
import tempfile
from pathlib import Path

EXIT_OK = 0
EXIT_USAGE = 2          # argparse 自己用 2
EXIT_INPUT = 3
EXIT_CONVERT = 4
EXIT_EXISTS = 5
EXIT_WRITE = 6

DEFAULT_MAX_MB = 50
HARD_MAX_MB = 2048

_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]+://")
_RESERVED_NAME_RE = re.compile(
    r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?$", re.IGNORECASE
)
_BAD_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def fail(code: int, message: str) -> "NoReturn":  # type: ignore[name-defined]
    """打印一行诊断到 stderr 并以给定退出码结束；message 只放路径/字节数/异常类型。"""
    print(f"markitdown_ingest: ERROR: {message}", file=sys.stderr)
    raise SystemExit(code)


def _force_utf8(stream) -> None:
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def resolve_input(raw: str, max_bytes: int, root: str | None) -> tuple[Path, int]:
    """校验输入并返回 (resolved_path, size_bytes)；不合格直接 SystemExit(EXIT_INPUT)。"""
    if not raw or not raw.strip():
        fail(EXIT_INPUT, "empty input path")
    if raw != raw.strip():
        fail(EXIT_INPUT, "input path has leading/trailing whitespace")
    low = raw.lower()
    if raw.startswith("\\\\") or raw.startswith("//"):
        fail(EXIT_INPUT, "UNC/network paths are not allowed; copy the file locally first")
    if _SCHEME_RE.match(raw) or low.startswith(("file:", "data:", "mailto:", "urn:")):
        fail(EXIT_INPUT, "only local files are accepted (URLs/URIs are rejected)")
    if any(part == ".." for part in re.split(r"[\\/]+", raw)):
        fail(EXIT_INPUT, "path containing '..' is rejected")
    if _RESERVED_NAME_RE.match(Path(raw).name):
        fail(EXIT_INPUT, "reserved Windows device name is not a regular file")
    try:
        path = Path(raw).expanduser().resolve(strict=True)
    except (FileNotFoundError, OSError, RuntimeError):
        fail(EXIT_INPUT, f"input not found or not accessible: {raw}")
    if not path.is_file():
        fail(EXIT_INPUT, f"input is not a regular file: {raw}")

    if root is not None:
        if not root.strip():
            fail(EXIT_INPUT, "--root is empty")
        try:
            root_path = Path(root).expanduser().resolve(strict=True)
        except (FileNotFoundError, OSError, RuntimeError):
            fail(EXIT_INPUT, f"--root not found or not accessible: {root}")
        if not root_path.is_dir():
            fail(EXIT_INPUT, f"--root is not a directory: {root}")
        try:
            path.relative_to(root_path)
        except ValueError:
            fail(EXIT_INPUT, f"input escapes --root ({root_path}): {raw}")

    try:
        size = path.stat().st_size
    except OSError:
        fail(EXIT_INPUT, f"cannot stat input: {raw}")
    if size == 0:
        fail(EXIT_INPUT, f"input file is empty: {raw}")
    if size > max_bytes:
        fail(
            EXIT_INPUT,
            f"input too large: {size} bytes > limit {max_bytes} bytes "
            f"({max_bytes // (1024 * 1024)} MB): {raw}",
        )
    return path, size


def safe_stem(path: Path) -> str:
    stem = _BAD_FILENAME_CHARS.sub("_", path.stem).rstrip(" .")
    return stem or "document"


def resolve_output(in_path: Path, out_dir_arg: str) -> Path:
    out_dir = Path(out_dir_arg).expanduser()
    try:
        out_dir = out_dir.resolve(strict=False)
    except (OSError, RuntimeError):
        fail(EXIT_WRITE, f"cannot resolve --out directory: {out_dir_arg}")
    if out_dir.exists() and not out_dir.is_dir():
        fail(EXIT_WRITE, f"--out is not a directory: {out_dir}")
    dest = out_dir / (safe_stem(in_path) + ".md")
    if dest == in_path:
        fail(EXIT_INPUT, "refusing to overwrite the input file itself")
    return dest


def convert_to_markdown(path: Path) -> str:
    """调用 markitdown；库内部 stdout 噪声重定向到 stderr，避免污染 --out 之外的 stdout 模式。"""
    try:
        from markitdown import MarkItDown
    except Exception as exc:  # 不让异常消息（可能含环境信息）直接落到日志
        fail(EXIT_CONVERT, f"markitdown is not importable: {type(exc).__name__}")
    try:
        converter = MarkItDown(enable_plugins=False)
        with contextlib.redirect_stdout(sys.stderr):
            result = converter.convert(str(path))
    except Exception as exc:
        fail(
            EXIT_CONVERT,
            f"conversion failed: {type(exc).__name__} "
            "(unsupported or corrupt input?)",
        )
    text = getattr(result, "markdown", None)
    if text is None:
        text = getattr(result, "text_content", "") or ""
    if not isinstance(text, str):
        text = str(text)
    if not text.strip():
        fail(
            EXIT_CONVERT,
            "conversion produced empty text (image-only/scanned document? OCR is not enabled)",
        )
    if not text.endswith("\n"):
        text += "\n"
    return text


def write_stdout(text: str) -> None:
    data = text.encode("utf-8")
    sys.stdout.flush()
    buf = getattr(sys.stdout, "buffer", None)
    if buf is not None:
        buf.write(data)
        buf.flush()
    else:
        sys.stdout.write(text)
        sys.stdout.flush()


def write_output(dest: Path, text: str, force: bool) -> int:
    """写文件；返回写入字节数。非 force 用 O_EXCL，force 用临时文件 + os.replace。"""
    data = text.encode("utf-8")
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        fail(EXIT_WRITE, f"cannot create --out directory ({type(exc).__name__}): {dest.parent}")
    try:
        if not force:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
            fd = os.open(str(dest), flags, 0o644)
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
        else:
            fd, tmp_name = tempfile.mkstemp(
                prefix=".markitdown_", suffix=".tmp", dir=str(dest.parent)
            )
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(data)
                os.replace(tmp_name, str(dest))
            except BaseException:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
    except FileExistsError:
        fail(EXIT_EXISTS, f"output exists (use --force to overwrite): {dest}")
    except OSError as exc:
        fail(EXIT_WRITE, f"cannot write output ({type(exc).__name__}): {dest}")
    return len(data)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="markitdown_ingest.py",
        description="Convert one local document (PDF/DOCX/PPTX/XLSX/HTML/...) to Markdown.",
        epilog="exit codes: 0 ok, 2 usage, 3 input rejected, 4 conversion failed/empty, "
        "5 output exists (use --force), 6 write failed",
    )
    parser.add_argument("file", help="local input document (URLs and '..' paths are rejected)")
    parser.add_argument("--out", metavar="DIR", help="write DIR/<stem>.md instead of stdout")
    parser.add_argument("--force", action="store_true", help="overwrite an existing output file")
    parser.add_argument(
        "--max-mb",
        type=float,
        default=DEFAULT_MAX_MB,
        help=f"input size limit in MB (default {DEFAULT_MAX_MB})",
    )
    parser.add_argument(
        "--root",
        metavar="DIR",
        help="optional read jail: resolved input must stay inside DIR",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    _force_utf8(sys.stdout)
    _force_utf8(sys.stderr)
    parser = build_parser()
    args = parser.parse_args(argv)
    if not (0 < args.max_mb <= HARD_MAX_MB):
        parser.error(f"--max-mb must be in (0, {HARD_MAX_MB}]")
    max_bytes = int(args.max_mb * 1024 * 1024)

    in_path, in_size = resolve_input(args.file, max_bytes, args.root)
    if args.out is not None:
        dest = resolve_output(in_path, args.out)
        if dest.exists() and not args.force:
            fail(EXIT_EXISTS, f"output exists (use --force to overwrite): {dest}")
        text = convert_to_markdown(in_path)
        written = write_output(dest, text, args.force)
        print(f"ok path={dest} chars={len(text)} bytes={written} input_bytes={in_size}")
    else:
        text = convert_to_markdown(in_path)
        write_stdout(text)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
