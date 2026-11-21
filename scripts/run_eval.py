"""평가 실행 진입점. `lexguard eval run`과 같다 (PRD의 run_eval.sh 대응).

사용: python scripts/run_eval.py --mode system --batch 10
"""

import sys

from lexguard.cli import app

if __name__ == "__main__":
    app(["eval", "run", *sys.argv[1:]])
