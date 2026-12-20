"""Local adapter for the hosted browser test, with the same process isolation as Cloud Run."""
from pathlib import Path
import sys
sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (1,0)]
from test_public_host import PublicTest


if __name__ == "__main__":
    test = PublicTest()
    test.setUp()
    try:
        print(test.server.server_port, flush=True)
        for line in sys.stdin:
            pass
    finally:
        test.doCleanups()
