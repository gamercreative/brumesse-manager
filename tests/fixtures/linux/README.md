# Linux fixtures

**Not captured on a real machine yet.** No Linux machine was reachable while Phase C was written,
so these files are hand-written to the documented output format of each tool on Ubuntu 24.04
(procps, iproute2, systemd 255). They pin down the parsing; they don't prove the formats.

To replace them with real output, run `./capture.sh` on lab-main from this folder and commit the
result. Then run the tests on the Mac: any parsing difference shows up as a failing test.
