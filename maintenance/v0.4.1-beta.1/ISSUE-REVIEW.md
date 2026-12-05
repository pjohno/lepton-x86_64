# Host maintenance issue review — 2026-12-04

The public [open issue listing](https://github.com/pjohno/lepton-x86_64/issues)
showed #43 (multi-account GUI), #37 (shared folders), #15 (RetroArch image-switch
storage), #22 (Steam independence), #41 (TV apps) and #42 (VR).

- [#43](https://github.com/pjohno/lepton-x86_64/issues/43): account selection
  already exists at the base. Keep it throughout tool selection; the complete
  account-choice, Install Game, Google and Android Library fixtures exercise it.
- [#37](https://github.com/pjohno/lepton-x86_64/issues/37): reviewed the request
  and discussion. Existing source implements default and custom shared-folder
  control; retain the shared-folder regressions and manual Deck acceptance.
- [#15](https://github.com/pjohno/lepton-x86_64/issues/15): the listing identifies
  stale emulated storage after switching images. Same-platform maintenance
  preserves fingerprints, reset uses canonical managed profile actions, and
  cross-image migration remains excluded. Detailed issue body was unavailable
  through the public reader; RetroArch reproduction remains a manual test.
- [#22](https://github.com/pjohno/lepton-x86_64/issues/22): reviewed request for
  UMU/Steam-independent installation and owner's deferral until reliable Steam
  support. A broader installation model is outside this patch.
- #41/#42 remain outside the user's maintenance scope.

The base includes PR #49/#50 host test fixes. Local workflow failures during
this continuation were investigated: shared supplementary-group fixture needs
an unsandboxed test run; explicit tool selection needs complete synthetic tool
metadata/registrations; backup assertions must include the new config backup;
GUI answers need the new tool prompt. Production validation was retained.

GitHub CLI is unauthenticated here. The public Actions page exposed no run
results, so current upstream run conclusions and some issue bodies/comments
could not be verified. No GitHub write action was attempted. These limitations
do not prevent local source testing or candidate packaging.

## Follow-up review — 2026-12-05

The public listing still exposes the same six issues. Individual #15/#43 pages
were unavailable to the public reader, so new comments and resolution status
could not be independently confirmed. No GitHub write was attempted.

The new Manage Games flow explicitly selects a Steam account when needed (#43).
Completion preserves add-to-Steam eligibility when another account may still need
a shortcut. Existing shared-folder controls/tests remain (#37). Menu launchers
use standalone app data without Steam, but do not claim a general UMU installer
or non-Steam installation model (#22). Reset delegates to the canonical profile
planner and preserves strict runtime identity; cross-image migration remains
excluded (#15). TV/VR remain outside this host maintenance release (#41/#42).
