# Chain codes

Codes that will show whether a private record of 2027 baseball predictions was changed after the fact.

- Every entry in the record is locked with a code built from its own content and the code before it. The newest code therefore stands for everything recorded so far
- During the season the newest code is published here soon after a game is locked, meant to be before its first pitch. The file is `heads/<year>.txt`: a time and a code on each line. Each commit's message carries the same code
- After the season the record itself is published. Anyone can then run `verify.py` to check that no entry was changed, removed or added later, and that each game was locked before it was played

**What you can read from it today: nothing.** The codes are SHA-256 hashes that include a secret random value for every entry, so they can't be turned back into a prediction, even by trying every possible one. The random values are published with the record.

## Check it yourself

`verify.py` needs Python 3.9 or newer and nothing else. Try it on the made-up sample:

```
python verify.py sample/record.jsonl --heads sample/heads.csv --first-pitch sample/first_pitch.csv
```

Change any character in `sample/record.jsonl` and run it again. After the season, with the real record:

```
python verify.py record-2027.jsonl.gz --repo colinegerter-dotcom/castellanos-chain-heads
```

That reads the codes from this repository through GitHub, and each game's actual first pitch from MLB's public feed. How the codes are built is in [ROW_FORMAT.md](ROW_FORMAT.md).

## What this proves, and what it doesn't

- **The times are GitHub's.** Each code is committed through GitHub's API, which signs the commit. The verifier uses the time GitHub verified that signature, not a date written by the author
- **It doesn't stop the owner from editing the private record.** It makes an edit show, for everything up to the last published code
- **It doesn't cover what was never recorded.** Games the system missed are entries of their own, so gaps can be counted
- **Codes can go missing from here** if the owner rewrites this repository's history. A copy made by anyone else would show that
- Some content, such as prices that belong to a data provider, may be held back from the published record. Its hashes stay in the chain and the verifier says how many entries it can't show
