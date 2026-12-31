# -*- coding: utf-8 -*-
"""鱼显 exe 启动入口：双击默认实机模式；保留命令行 --demo / --shot 等调试参数兼容。"""
import sys

from rf4next.app import main


if __name__ == "__main__":
    cli_args = sys.argv[1:] or ["--live"]
    sys.exit(main(cli_args))
