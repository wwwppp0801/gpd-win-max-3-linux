"""支持 python3 -m oled_saver 运行。"""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
