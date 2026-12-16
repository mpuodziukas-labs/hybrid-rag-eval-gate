# Controls

This is a control template, not an operating control. Each row names a NIST control this repo supports and the command that shows it. "Supports" means the repo is evidence toward the control. It does not mean that any system has put the control in place or that the control works there.

<!-- controls:begin sha=9360d6a9 -->
| framework | control | control title | what this repo does | proving command |
|---|---|---|---|---|
| NIST AI RMF 1.0 | MEASURE 2.1 | AI systems evaluated for trustworthy characteristics | Runs the golden cases and baseline gate that hold router tier, hops and context size. | `python3 verify.py` |
| NIST SP 800-53 Rev 5 | SA-11 | Developer Testing and Evaluation | Runs the gate and the pytest suite on the working tree and a fresh clone. | `make test` |
| NIST SP 800-53 Rev 5 | SA-11(7) | Verify Scope of Testing and Evaluation | Plants single router or gate changes and requires verify to go RED on each. | `make mutants` |
| NIST SP 800-53 Rev 5 | SI-7 | Software, Firmware, and Information Integrity | Compares the README results line with a fresh run of report.py. | `make check` |
<!-- controls:end -->

The OSCAL file [controls/assessment-results.json](controls/assessment-results.json) also holds the 4 SP 800-53 and AI RMF rows. The receipts-to-oscal tool wrote it in OSCAL 1.1.x from one run of each command. It leaves out the CSF 2.0, SSDF and AI 600-1 rows, because the tool reads only SP 800-53 and AI RMF ids. A script writes this page. To change it, edit the row source and rebuild.
