#!/usr/bin/env python3
"""Record the source and output fingerprints after an agent has reviewed each client."""
import argparse
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
import clients


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reviewer', required=True, help='实际审阅者和本次依据；本命令不执行语义适配')
    args = parser.parse_args()
    record = clients.record_rule_review(REPO, args.reviewer)
    print(f"已记录 {len(record['rules'])} 个已审阅成品；未执行规则生成或安装。")


if __name__ == '__main__':
    main()
