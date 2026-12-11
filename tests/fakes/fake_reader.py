"""A stand-in for a local read-only lookup command, such as a CRM reader. Synthetic; it talks to
nothing. It prints what it was asked, so a test can see the exact arguments that reached it."""

import sys

if __name__ == "__main__":
    print("synthetic reader: %s" % " | ".join(sys.argv[1:]))
