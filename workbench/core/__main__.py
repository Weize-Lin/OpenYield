"""One entrypoint for independently scoped assessment units."""
import importlib
import sys
COMMANDS={"run":"run_unit","saved-check":"saved_checks","ais":"ais_audit","monitor":"monitor","proposal":"proposal_review","upload":"upload_unit","acs":"acs_audit","hscs":"hscs_audit","mnis-selection":"mnis_selection_audit","other-control":"other_algorithms","physical-probe":"physical_selection_probe","physical-replay":"physical_probe_audit","other-report":"other_algorithm_report"}
COMMANDS.update({"five-check":"five_replay","pack-evidence":"pack_algorithm_evidence","center-probe":"hscs_verified_center_probe","hscs-factorial":"hscs_factorial_probe"})
def main():
    if len(sys.argv)<2 or sys.argv[1] in ("-h","--help"):
        print("Usage: python -m workbench.core {"+",".join(COMMANDS)+"} [arguments]")
        return 0
    command=sys.argv.pop(1)
    if command not in COMMANDS:
        print("Unknown unit: "+command);return 2
    return importlib.import_module("workbench.core."+COMMANDS[command]).main()
if __name__=="__main__":raise SystemExit(main())
