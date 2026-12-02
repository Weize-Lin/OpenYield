"""One entrypoint for independently scoped assessment units."""
import importlib
import sys
COMMANDS={"run":"run_unit","saved-check":"saved_checks","ais":"ais_audit","monitor":"monitor","proposal":"proposal_review","upload":"upload_unit"}
def main():
    if len(sys.argv)<2 or sys.argv[1] in ("-h","--help"):
        print("Usage: python -m workbench.core {run,saved-check,ais,monitor,proposal,upload} [arguments]")
        return 0
    command=sys.argv.pop(1)
    if command not in COMMANDS:
        print("Unknown unit: "+command);return 2
    return importlib.import_module("workbench.core."+COMMANDS[command]).main()
if __name__=="__main__":raise SystemExit(main())
