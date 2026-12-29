"""Old updater argument parser extracted from 2d3ebf3f318aa5b496cdcb78f99b8c866aaa6dae (parse only; no I/O)."""
import argparse
COMPONENTS={"ui": None}

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('command', choices=('status', 'check', 'apply', 'boot-ok'))
    ap.add_argument('--now', action='store_true', help='ignore INSTALL_HOURS')
    ap.add_argument('--no-reboot', action='store_true', help='stage and arm the trial, but do not reboot')
    ap.add_argument('--json', action='store_true', help='status: print the public status document (phase, progress, notes)')
    a = ap.parse_args(argv)
    assert a.command == "check", "legacy scheduled work must only check"

if __name__ == "__main__": main()
