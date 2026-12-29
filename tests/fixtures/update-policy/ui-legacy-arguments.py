"""Old updater argument parser extracted from 2d3ebf3f318aa5b496cdcb78f99b8c866aaa6dae (parse only; no I/O)."""
import argparse
COMPONENTS={"ui": None}

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('command', choices=('status', 'check', 'apply', 'rollback'))
    parser.add_argument('--component', default='ui', choices=sorted(COMPONENTS))
    parser.add_argument('--now', action='store_true', help='ignore INSTALL_HOURS')
    parser.add_argument('--json', action='store_true', help='status: print the public status document (phase, progress, notes)')
    args = parser.parse_args(argv)
    assert args.command == "check", "legacy scheduled work must only check"

if __name__ == "__main__": main()
