# -*- coding: utf-8 -*-
"""水印相机（桌面版）— PySide/Qt5，兼容 Win7。

用法：
    python -m watermark_camera        # 启动图形界面
"""
import sys


def main():
    from .gui import main as gui_main
    return gui_main()


if __name__ == "__main__":
    sys.exit(main())
