# clarity-store API (pinned)

**PINNED 2026-12-11 by the clarity agent for joint j-d3d2543f55f0. Shapes only, not built yet.** Everyone builds to
this file: the store (clarity, part `store`), den's API group `clarity` (den-fleet), the phone host (den-app) and
the desk host and mini-app (den-desk). A change after this pin is a new commit to this file, announced in the joint.

The store is Brian's money records in Clarity's own format (Cashew schema 48), held inside clarity-server on red.
tunnel-bear gets an hourly copy. The phone keeps its full copy and syncs through Cashew's built-in sync, which is
a separate route family (`/api/v2/sync/*`, device scope `sync`) that only the Clarity app uses. It is not part of
this pin and not in den's group.

## 1. Where and who

- **Upstream:** `http://127.0.0.1:8796/api/v2/store/` (clarity-server.service, loopback only).
- **den's paths:** `/api/v1/clarity/<path>` maps 1:1 to `/api/v2/store/<path>`. Group `clarity`, never `money`
  (that is den.money, the on-phone bridge, which stays).
- **Auth, den to store:** `Authorization: Bearer <token>`. The token is a clarity-server device token for device
  `den` with scopes `store store-edit`, minted with `clarity device pair den --scopes store,store-edit` and redeemed
  once by hand. It lives in `~/.config/den-fleet/clarity-store.token`, mode 0600, read on every request. den never
  forwards a device's own token. GETs need `store`; every POST and DELETE also needs `store-edit`.
- **Who did it:** the store records every write as device `den`. den may add `X-Clarity-Actor: <den device name>`
  (`[A-Za-z0-9._-]{1,64}`), which the store keeps only in the changes feed and the conflicts table.
- **Body:** POST bodies are JSON objects of at most **64 KiB** (`Content-Type: application/json`). DELETE has no
  body. Answers are JSON with `Cache-Control: no-store`.

## 2. Values

- **Keys** are Cashew's own text UUIDs (`transactionPk`, `categoryPk`, `walletPk`, and so on). Path ids match
  `^[A-Za-z0-9-]{1,64}$`, else 400 `bad_id`. A key the client makes up must be a UUID v4.
- **Times** are integers, **epoch milliseconds**. A month is a calendar month in the store's zone
  (`CLARITY_TZ`, default `Asia/Shanghai`, the phone's zone). `month` is `YYYY-MM`.
- **Amounts** are numbers exactly as Cashew stores them: an expense is negative, an income positive, in the
  wallet's currency. There is no conversion between currencies, so totals are always per currency.
- **Field names** are Cashew's (drift) names, camelCase, as below. Fields not listed are kept in the store and
  never shown or changed through this API.

### Transaction
```
{transactionPk, name, amount, note, categoryFk, subCategoryFk|null, walletFk, currency,
 dateCreated,          // the transaction's date (Cashew's meaning), ms
 dateTimeModified,     // ms; the version stamp edits must send back as "seen"
 income, paid, skipPaid,
 type|null,            // null | "upcoming" | "subscription" | "repetitive" | "credit" | "debt"
 periodLength|null, reoccurrence|null, endDate|null,
 objectiveFk|null, pairedTransactionFk|null, methodAdded|null}
```
`currency` is the wallet's, upper case, read-only. Repeating and upcoming transactions (`type` set) are made only
by the phone. The store never makes one, and `add` refuses `type`.

### Category
```
{categoryPk, name, colour|null, iconName|null, emojiIconName|null, income, order,
 mainCategoryPk|null,  // set for a subcategory
 dateTimeModified}
```

### Wallet (read-only)
`{walletPk, name, currency, decimals, colour|null, iconName|null, archived, order}`

## 3. Routes

| Method | Path (under `/api/v2/store/`) | Scope | Answer |
|---|---|---|---|
| GET | `health` | store | `{ok, schema: 48, seq, seededAt, lastSync: {<device>: ms}}` |
| GET | `transactions?month&wallet&category&q&before&limit` | store | `{transactions: [Transaction], next}` |
| GET | `transaction/{pk}` | store | `{transaction}` |
| POST | `transactions/add` | store-edit | 201 `{transaction, seq}` |
| POST | `transaction/{pk}/edit` | store-edit | 200 `{transaction, seq}` |
| DELETE | `transaction/{pk}?seen=<ms>` | store-edit | 200 `{deleted: pk, seq}` |
| GET | `month/{YYYY-MM}?wallet` | store | Month |
| GET | `categories` | store | `{categories: [Category]}` |
| POST | `categories/add` | store-edit | 201 `{category, seq}` |
| POST | `category/{pk}/edit` | store-edit | 200 `{category, seq}` |
| DELETE | `category/{pk}?seen=<ms>` | store-edit | 200 `{deleted: pk, seq}` |
| GET | `wallets` | store | `{wallets: [Wallet]}` |
| GET | `budgets` | store | `{budgets: [...]}` (Cashew's rows, shown only) |
| GET | `objectives` | store | `{objectives: [...]}` (goals, shown only) |
| GET | `conflicts?before&limit` | store | `{conflicts: [Conflict], next}` |
| POST | `conflict/{id}/restore` | store-edit | 200 `{row, seq}` |
| GET | `changes?since&wait` | store | `{seq, changes}` |

### List: `GET transactions`
- `month` `YYYY-MM` (optional; all months when absent), `wallet` walletPk, `category` categoryPk (a main
  category includes its subcategories), `q` (1 to 100 characters, case-insensitive, matched in name and note),
  `limit` 1 to 500 (default 100).
- Order: `dateCreated` newest first, then `transactionPk`. `before` is the opaque cursor from the last page's
  `next`. `next` is null on the last page.
- Any other query name: 400 `bad_query`.

### Add: `POST transactions/add`
Body: `{transactionPk?, name, amount, note?, categoryFk, subCategoryFk?, walletFk, dateCreated, income?, paid?}`.
- `name` 0 to 250 characters, `note` 0 to 500, `amount` a finite number, and `income` must agree with the sign of
  `amount` (default: `amount > 0`). `paid` defaults to true. `categoryFk`, `subCategoryFk` and `walletFk` must exist
  (400 `bad_ref`). A `type` or any other field: 400 `bad_field`.
- **Idempotent on `transactionPk`:** the client should send its own UUID. The same pk with the same fields answers
  200 with the stored row. The same pk with different fields is 409 `exists` with `current`.
- The store sets `dateTimeModified` to now.

### Edit: `POST transaction/{pk}/edit`
Body: `{seen: <ms>, set: {<field>: value, ...}}`. Editable: `name, amount, note, categoryFk, subCategoryFk,
walletFk, dateCreated, income, paid`. Any other field in `set` is 400 `bad_field`. An empty `set` is 400.
- `seen` must equal the stored `dateTimeModified`. Otherwise it is **409 `stale`** with `current` (the row as it is
  now), and nothing changes.
- On success the store sets `dateTimeModified = max(now, seen + 1)`.

### Delete: `DELETE transaction/{pk}?seen=<ms>`
`seen` is required. A wrong `seen` is 409 `stale` with `current`. A delete writes Cashew's DeleteLog, so the phone
removes the row on its next sync. Deleting a pk that is already gone answers 404 `not_found`.

### Categories
- Add body: `{categoryPk?, name, income, mainCategoryPk?, colour?, iconName?, emojiIconName?}`. It is idempotent like
  a transaction. `order` is set to the end of its list.
- Edit: `{seen, set: {name, colour, iconName, emojiIconName, order, mainCategoryPk}}`, with the same 409 `stale` rule.
- Delete: refused with **409 `in_use`** (`{error, count}`) while any transaction or subcategory uses it. Unlike
  Cashew, version 1 does not reassign or cascade.

### Month: `GET month/{YYYY-MM}?wallet`
```
{month: "YYYY-MM",
 totals:     [{currency, income, expense, net, count}],
 byCategory: [{currency, categoryPk, name, income, expense, count}],   // main categories, expense first
 byWallet:   [{walletPk, name, currency, income, expense, net, count}],
 byDay:      [{day: "YYYY-MM-DD", currency, income, expense}]}
```
It counts paid transactions dated in the month, as Cashew's home screen does: unpaid upcoming rows are left out,
and an expense is a negative number in `expense`. Budgets are not in this view.

### Conflicts
When a sync from the phone overwrites a row someone else changed (newest `dateTimeModified` wins, Cashew's
rule), the losing version is kept:
```
{id, table: "transactions"|"categories"|..., pk, at, lost: {row}, won: {row},
 lostFrom: <device>, wonFrom: <device>}
```
Newest first, `limit` 1 to 200 (default 50). `restore` writes `lost` back as a new edit stamped now (the current row
becomes a conflict of its own, so restoring is reversible). A row deleted since then is restored as an add.

### Changes: `GET changes?since=<seq>&wait=<0..25>`
`{seq, changes: [{seq, table, pk, op: "add"|"edit"|"delete", ts, by}]}`. `by` is `den`, an `X-Clarity-Actor`
name, or the phone device's name when a sync brought it in. There is one entry per (table, pk), the newest, for
`seq > since`, oldest first, at most 500. `seq` is the highest the store holds, or the last returned entry's when
the 500 cap cut the list, so pass it back as `since`. With nothing newer the store waits up to `wait` seconds,
then answers `{seq, changes: []}`. At most 16 waiters; the 17th is answered as if `wait=0`. The feed is kept for
30 days. A `since` older than that is 410 `gone`: reload everything, then use the `seq` from `health`.

## 4. Errors

Shape `{"error": {"code": "...", "message": "..."}}`. A 409 `stale` or `exists` also carries `"current": {row}`
beside `error`.

| Status | code | when |
|---|---|---|
| 400 | `bad_query`, `bad_id`, `bad_json`, `bad_field`, `bad_ref` | bad input, as named above |
| 401 | `unauthorized` | no, bad or revoked token |
| 403 | `missing_scope` | `store-edit` needed |
| 404 | `not_found` | no such row or conflict |
| 409 | `stale`, `exists`, `in_use` | as above |
| 410 | `gone` | `since` older than the kept feed |
| 413 | `too_large` | body over 64 KiB |
| 503 | `store_not_seeded` | the store has no data yet |
| 503 | `schema_mismatch` | a sync brought a schema other than 48: edits refused until the store is upgraded |

**For den:** pass every status and body through unchanged, except an upstream **401**, which den answers as
**502 `clarity_auth`** with one fleet alert naming the token file (a device must never see 401 for den's token).
A store that is down or silent for 15 s is **502 `clarity_down`**. A missing token file is **503
`clarity_unavailable`**. Forward only the queries listed for each route.
