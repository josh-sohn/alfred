"""A stand-in orchestrator for tests. Synthetic; it talks to nothing.

  fake_orchestrator.py ask <request id>   records its arguments and stdin in FAKE_ORCHESTRATOR_LOG
  fake_orchestrator.py answers            prints FAKE_ORCHESTRATOR_ANSWERS (a JSON file), the
                                          way an orchestrator's reply listing would
FAKE_ORCHESTRATOR_EXIT makes either exit with that code.
"""

import json
import os
import sys


def main(argv):
    code = int(os.environ.get("FAKE_ORCHESTRATOR_EXIT") or 0)
    if argv[1] == "ask":
        with open(os.environ["FAKE_ORCHESTRATOR_LOG"], "a", encoding="utf-8") as log:
            log.write(json.dumps({"argv": argv[2:], "stdin": json.loads(sys.stdin.read())}) + "\n")
    elif argv[1] == "answers":
        with open(os.environ["FAKE_ORCHESTRATOR_ANSWERS"], encoding="utf-8") as answers:
            sys.stdout.write(answers.read())
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv))
