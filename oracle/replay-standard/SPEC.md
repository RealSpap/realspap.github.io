# Authority Claim Replay: SPEC (draft of 27 November 2026)

Licence: CC0 1.0 (public domain dedication). Anyone may copy, change and implement this without asking.
Source: drawn from the frozen files of Replay Standard v0.1, frozen on 14 November 2026, posted in the same folder as this file. They are cited below by relative name, with their md5. This text restates their rules in a shorter form. Where the two differ, the frozen standard wins and this file is wrong; where the frozen text and the frozen checker differ from each other, this file says so at that place.

| File | md5 |
|---|---|
| `REPLAY-STANDARD-v0.1.md` | 8a486b9c8f251ac2774397967ef91678 |
| `replay_verify.py` | aa6159f07ec19681b45c31954078a21c |
| `test_replay_verify.py` | 663fd5d0c15217436cac8e4bee45a9f0 |
| `MD5-STANDARD-14-11.txt` (the list of the md5 of the frozen files and of working files) | f95ac19e21b07dc9b11bacb06b067b62 |

Note on that list. It is a working file written in French on 14 November. Its lines 2 to 4 are the md5 of the three frozen files above; its line 1 cites an internal review round ("Q339") and its line 5 gives the md5 of an internal checklist, `FICHE-POSE-STANDARD-14-11.md`, which is not published here. Neither is part of the standard. Its line 13 also names a file that is not published here. Its lines 6 to 12 list the md5 of working and data files of the same folder.

## 1. What this is

A claim about who controls a smart contract ("the admin is a 3 of 5 multisig", "the delay is 48 hours") is worth what a stranger can replay. This spec fixes the smallest record that makes such a claim replayable and three possible answers to a replay. Anyone can write a claim, and anyone can run the replay and compare their answer with the author's.

A record answers five questions: which chain, which address, at which block, which call, which expected value. It adds three things that keep it honest: an expiry, a state (read or left unread) and the raw evidence the author saw. The frozen standard counts six fields (network, named point, replay command, expiry, state, raw evidence). The two countings are the same record: the address is inside the replay command, and the expected value is carried next to the state. The table in section 2 follows the five questions, then the three additions.

## 2. The claim record

### The file

A file is one JSON object with the key `standard`, whose value is `replay-standard/0.1`, and the key `records`, a non-empty list of records. Two records with the same `id` refuse the whole file. A file with no record never passes.

### The record

| Element | Key in the record | What it holds |
|---|---|---|
| chain | `network` | An object: `name`, and `chainId` (integer) for an EVM chain or `genesisHash` (string) for a Solana cluster; optional `genesisBlockHash`. A node that answers with another identifier is discarded. |
| block | `point` | An object: `kind` is `block` (an EVM block) or `slot` (Solana, which only dates the read), and `number`, an integer of zero or more; the optional `read_at_utc` (a UTC time) says when the author read it, and the checker ignores it. The word `latest` is never a named point. |
| address and call | `replay` | An object: `method` (one read method from the closed list below), `params` (the list of parameters; the string `BLOCK` inside it is replaced by the block to replay at; for `eth_call` the call object holds `to` and `data` only, at most 1024 bytes of data; for `eth_getLogs` the filter holds `address`, `fromBlock`, `toBlock` and `topics` only), `select` (optional list of keys or indexes that picks one value out of the result; empty by default, which means the whole result), `nodes` (a list of https addresses) and `at` (optional, `point` by default: replay at the named block; `latest`: replay at the present state, for a promise that must keep holding). The address the claim is about sits inside `params`, not in a key of its own. |
| expected | `expected` | An object, present only when the author read the value: `value` (a string, a number, or a list or an object, compared as a whole) and optional `compare` (`equal`, `gte` or `lte`). A whole expected value that is a string starting with 0x is compared without regard to case; inside a list, case counts. |
| expiry | `expires` | An object: `valid_until`, a UTC date written `YYYY-MM-DDTHH:MMZ` or `YYYY-MM-DDTHH:MM:SSZ`. Another form, such as `2026-12-14` or one with `+00:00`, is refused. After it the claim is not replayed and not counted as true. |
| state | `state` | An object: `read` (true or false) and, when false, `cause`, a string saying why it was left unread. |
| raw evidence | `raw` | An object: `responses` (node address to the answer as JSON text) and `sha256`. Optional for the format; the strongest grade needs it. |

Every record also has `id` and `claim` (non-empty strings; the claim is the sentence in plain words). The required keys are `id`, `claim`, `network`, `point`, `replay`, `expires`, `state`, and `expected` when `state.read` is true. A record that lacks one is refused and the checker exits with code 2.

Rules the checker applies to the pair `point` and `replay.at`: a record replayed at its named point (`at` is `point`) must be an EVM record whose params carry the string `BLOCK` and write no block label of their own (`latest`, `pending`, `earliest`, `safe`, `finalized`); a `slot`, or any Solana record, requires `at` to be `latest`. Otherwise the record is refused. A node counts once per host and port.

Read methods accepted (nothing else, whether or not it is known to write): eth_call, eth_getCode, eth_getStorageAt, eth_getBlockByNumber, eth_chainId, eth_blockNumber, eth_getLogs (at most 50000 blocks), and for Solana getAccountInfo, getMultipleAccounts, getGenesisHash, getSlot, getBlockTime, getBalance. More rules of the checker: `eth_getBlockByNumber` takes `false` as its second parameter (the header only), otherwise the file is refused; the `fromBlock` and `toBlock` of an `eth_getLogs` filter are hexadecimal numbers (`toBlock` may be `BLOCK`); `genesisBlockHash`, when written, is `0x` followed by 64 hexadecimal digits and needs a `chainId`; a record larger than 512 KiB (counted on its canonical JSON) is refused; with `--trust-record-nodes` the checker asks only nodes whose address is an https host name that resolves to public addresses.

The reference checker ignores a key it does not know. The conformance kit of this folder is stricter on purpose (see its README): a profile of the kit, not a rule of the standard.

### Hashing rules (so that two implementations get the same digest)

- **Canonical form.** Every hash is taken over the ASCII bytes of one JSON text built like this: keys sorted by Unicode code point, separators comma and colon with no space, no line break, and every non-ASCII character written as `\uXXXX` with the four hexadecimal digits in lower case. A character above U+FFFF is written as two `\uXXXX` escapes (a surrogate pair, high then low). The short escapes are `\"`, `\\`, `\b`, `\f`, `\n`, `\r`, `\t`; every other control character below U+0020, and U+007F, is `\u00XX`; the slash `/` is not escaped. Integers are written in decimal with no plus sign, no leading zero and no exponent. Anything hashed holds only strings, integers, booleans, lists and objects, never a floating point number and never null. A JSON reader that keeps integers as double precision numbers loses the integers above 2^53; do not hash those through such a reader. A text with a duplicate key is outside the format: readers keep different values for it, so an implementation should reject it (the reference checker does not check this).
- **Raw evidence digest.** The answer of each node is kept as JSON text, and the checker hashes that text exactly as it is written in the record, whatever its spacing: it never rebuilds it from the parsed answer. The frozen standard keeps each answer as JSON text with its keys sorted, which is how the reference generator writes it (Python's default spacing); keeping the bytes received instead is an open point of the frozen standard. The `raw.sha256` field is the SHA-256 of the canonical JSON of the mapping from node address to that stored text. A node that failed stays in the evidence with its error and does not count. The digest covers the answers only, not the claim nor its expected value.
- **Three test vectors.** Each is the SHA-256, in hexadecimal, of the canonical form written under it. The forms are shown with their backslashes.

Vector 1: the object with `b` equal to 1, `a` equal to the string é and `c` equal to a list holding the string x and an object with `z` true.

```
{"a":"\u00e9","b":1,"c":["x",{"z":true}]}
7f5f923bdcb2f448cfd8d3ba5497f2ef02904a6ee465067e5c543c9c971d2fec
```

Hashing the same object with the é written as raw UTF-8 bytes, the wrong form, gives 7098e035...48ca.

Vector 2: the raw evidence digest of one node, `https://n1.example`, whose stored answer is the text `{"result":"0x01"}`.

```
{"https://n1.example":"{\"result\":\"0x01\"}"}
8958d2b69cbe0e03666ecfb60e6e97e37a0e719d7eafad3d445bb537d67921f3
```

Vector 3: a line break, an escape, a quote, a slash, a non-ASCII letter and a character above U+FFFF (U+1F600).

```
{"a":["\"q\"","back\\slash","tab\t","/"],"b":"line1\nline2 \u00e9 \ud83d\ude00","c":{"n":-5,"t":false}}
0cf78e9cace26e41e30eb6ebe2b1947ada9efff8ac5e0ad0554d32838e02d70c
```

The three digests were recomputed with the Python standard library at 12:27Z on 27 November 2026. Sorting keys by UTF-16 code unit, as a JavaScript default sort does, orders U+FF61 and U+1F600 the other way round: an implementation outside Python must sort by code point.

## 3. The three verdicts

A replay gives one verdict per claim, and only these three words are the names of the verdicts: OK, DIFFERENCE, UNREAD.

- **OK.** Every node that gave a readable value holds the expected value.
- **DIFFERENCE.** No node that gave a readable value holds the expected value. Offline, the same word is given when the saved raw evidence does not match its own digest or does not say the expected value.
- **UNREAD, with its cause.** Anything else: the nodes disagree, a node answered with something that cannot be read, the block was pruned, the claim expired, the author left it unread, the checker holds no node list for the network.

A node that fails (no answer, error, wrong chain) is absent and does not count. When only one node gave a readable value it alone decides, and the line carries the flag `one node` (the reference checker prints it as `un_seul_noeud`).

A replay asks nodes. Which nodes depends on the checker. The reference checker asks, by default, only the nodes of a closed list of public nodes written in the checker, and ignores any other node named by the record, with the flag `noeud_de_l_enregistrement_ignore`; with the option `--trust-record-nodes` it asks the nodes named by the record. A record whose nodes are all ignored, on a network that the checker holds no default node for, gives UNREAD.

Exit codes of the reference checker: 0 when no record gives DIFFERENCE, 1 when at least one does, 2 for an invalid file, 3 with `--strict` when at least one is UNREAD.

## 4. The rule: unreadable is never a zero

UNREAD is never turned into OK, never into DIFFERENCE and never into a number. A count of verdicts always prints all three totals. A node answer whose result is null, or is the empty code 0x (except for a code read), cannot be read: UNREAD. An answer with no result field at all, such as an error, counts as an absent node, like a node that is down. A node that is down tells you about the node, not about the claim. An empty string `""` is a value, not an absent answer: the reference checker compares it like any value and gives DIFFERENCE if it is not the expected one. Here the frozen text (`REPLAY-STANDARD-v0.1.md`) and the frozen checker differ: the text calls an empty answer UNREAD, the checker treats `""` as a value. This file describes the checker, and changing either frozen file would make version 0.2.

## 5. Expiry and reissue

The format requires an expiry for every record. For a record replayed at a named block, the expiry says until when the author stands behind the claim, not until when the past is true; it can be far. For a record replayed at the latest state, it should be short.

The format does not define a reissue. After its expiry a record gives UNREAD, never DIFFERENCE and never OK. To keep a claim checkable, its author writes a new record in a new dated file, and the old file stays as it was. There is no automatic reissue.

## 6. A true example and a false planted one

The three records are in `spec-exemples-27-11.json` (md5 6f60b5a9f177c176377869a1bdc179a7) in this folder. They are checked offline, with no network, with the reference checker: `python3 replay_verify.py --offline spec-exemples-27-11.json`. Replayed on 27 November 2026 at 12:27Z with the checker of md5 aa6159f07ec19681b45c31954078a21c, it printed: T1-true gave OK, F1-planted-false gave DIFFERENCE, U1-unread gave UNREAD; the summary was OK 1, DIFFERENCE 1, UNREAD 1, and the exit code was 1 because of the DIFFERENCE. The records expire on 25 November 2027 at 00:00Z; after that date the same command gives UNREAD three times, which is section 5 at work.

The raw answers of the examples were read on the chain by the author on 14 November 2026. A reader who replays them online asks the nodes today and may get another answer or UNREAD.

- **True (T1).** On Ethereum Sepolia (chain ID 11155111), block 12134347: calling selector 0x87cf4696 on the oracle at 0xB6F8474ccC71AF477c31c2DF663B3942ddfbf906 returns a 32-byte word ending in 0bdd80, which is 777600 as an integer. The unit and the meaning of that integer (a staleness window, in seconds) come from the contract's source, not from the chain. The raw evidence holds two answers with that word. Verdict: OK.
- **False, planted (F1).** The same record where the author wrote the word ending in 0bdd81 as the expected value. The raw answers still say 0bdd80. Verdict: DIFFERENCE. A claim that is wrong by one is caught.
- **Unread (U1).** The same call, but the author never read it and writes a cause; the cause written in the example file is an illustration, not a recorded event. No expected value, no verdict about the contract. Verdict: UNREAD, cause written. It is not a zero and not an OK.

## 7. What this spec does not say

- No score. It does not rate a project, a contract or a key. The word "grade" in the frozen standard means only how much a claim lets a stranger replay.
- No ranking. It does not order projects, and it names no safest or riskiest.
- It does not say a claim is true in meaning. A holder with no contract code is not a contract wallet, but who holds the key and how many people hold it is not on the chain.
- It does not prove two nodes are independent. Two endpoints can share an operator.
- It does not prove that the nodes ever gave the author's answers: raw evidence written by hand with its digest recomputed passes the offline check.
- A replay at a named block needs a node that still holds the block. A pruned node gives UNREAD, not a wrong answer.
- A replay at the latest state shows the present, not what held in between.
- A statement of absence (no event, no code) is only as strong as the window read: an empty list is a value, and the checker cannot tell it from a node that silently lacks the range.
- It defines no reissue of an expired claim (section 5).
- No signature scheme is defined. It has no enforcement and no incentive: it makes a promise checkable, it does not make anyone keep it.
