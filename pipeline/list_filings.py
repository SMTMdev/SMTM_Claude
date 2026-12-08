"""Write the file numbers of ActBlue's current Form 3X reports for the cycle, one per line."""
import sys

from fec_api import actblue_reports

nums = sorted(int(r["file_number"]) for r in actblue_reports())
open(sys.argv[1], "w").write("\n".join(map(str, nums)) + "\n")
print(len(nums), "filings:", nums)
