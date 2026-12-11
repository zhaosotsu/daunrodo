# -*- coding: utf-8 -*-
"""daunrodo —— 本地下载面板（B 站视频 / 音频、网易云音乐、小红书）。"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from daunrodo.server import serve  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="daunrodo",
        description="daunrodo —— 本地下载面板（B 站视频 / 音频、网易云音乐、小红书）",
    )
    parser.add_argument("-p", "--port", type=int, default=8080, help="监听端口，默认 8080")
    parser.add_argument("--no-browser", action="store_true", help="启动时不自动打开浏览器")
    args = parser.parse_args()
    serve(port=args.port, open_browser=not args.no_browser)


if __name__ == "__main__":
    main()
