# How the codes are built

Fixed before the 2027 season. All hashes are SHA-256.

## In the private record

Every new entry, in any table, gets the next link in one single chain:

```
row_hash   = SHA256( salt + row )
chain_hash = SHA256( prev_hash + row_hash )
```

- **`salt`**: 32 random bytes, different for every entry, secret until the season is over
- **`row`**: the whole entry as text, in UTF-8. The text is what PostgreSQL 17 gives for `to_jsonb(entry)::text` with the time zone set to UTC. The published record contains this exact text, so nobody has to rebuild it
- **`prev_hash`**: the `chain_hash` of the link before. For the first link, 32 zero bytes
- `+` joins raw bytes, not hexadecimal text

`chain_hash`, written as 64 hexadecimal characters, is the code published here.

## In the published record

One JSON object per line, in chain order (UTF-8, may be gzipped):

| Field | Meaning |
|---|---|
| `seq` | Position in the chain. Always rises. Numbers can be skipped when the database cancels a write, and that is harmless: a removed link would break `prev_hash` |
| `tbl`, `row_id` | Which table the entry is in, and its number there |
| `row_hash`, `prev_hash`, `chain_hash` | As above, in hexadecimal |
| `salt`, `row` | As above, `salt` in hexadecimal. Both are left out for an entry that is held back |

The verifier reads three things inside a `row`: `id` in every table, and `game_id` in the table `bets`, which has one entry for every game that was locked, whatever was decided. `game_id` is MLB's own game number.

## What the verifier checks

1. Each `row` and `salt` gives its `row_hash`, and each link follows the one before
2. Entries in the tables `bets`, `predictions`, `grades`, `misses`, `freezes` and `rule_settings` are all shown, never held back
3. Every code published here is in the chain, in the order it was published, in a commit whose signature GitHub verified
4. For each entry in `bets`, the first published code at or after it was public before the game's actual first pitch
5. It reports how many entries are held back or newer than the last published code, because those aren't proven
