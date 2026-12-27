# RUNBOOK — タイムライン収集

目的: `data/gofile-feed.json` を更新する。X のデータは X MCP の読み取りツールだけから取る。スクリプトは X を呼ばない。gofile.io の URL を開かない。

## Step 1: 回を始める

```bash
python3 bin/plan.py --new-run
```

JSON が 1 行出る。`calls` の各要素は `tool` と `arguments` を持つ。

- `"done": true` ならこの回は終わり。
- `"wait_seconds"` があるときは 60 秒待って `python3 bin/plan.py` を実行する。`--new-run` は付けない。

`--new-run` のとき、友人側フィードを取得して `state/friend_index.json` を更新する。取得に失敗してもキャッシュで続行する。

## Step 2: 並んだ X の呼び出しを実行する

`calls` のすべてについて、印字された `tool` と `arguments` をそのまま使う。毎回、`get_users_timeline`（タイムライン）、`search_posts_all` の `sort_order: "relevancy"`（話題）、`sort_order: "recency"`（最新）が並ぶ。検索結果に entities が無いときは、そのあと `get_posts_by_ids` が並ぶ。続きページでは `pagination_token` または `next_token` が付く。

結果はファイルに保存し、どの path がどの `call_id` か覚えておく。

## Step 3: 取り込み

```bash
python3 bin/ingest.py C1=<path> C2=<path>
```

標準出力は次の計画。`"done": false` で `calls` があるときは Step 2 に戻る。`"done": true` ならこの回は終わり。

タイムライン・話題・最新のページが残っているあいだは履歴収集を出さない。3 つが終わったあと、残りの枠で `search_posts_all` のアカウント履歴を進める。

## 確認

```bash
python3 bin/validate.py
python3 -m unittest discover -s tests -v
```

## 公開

回が終わったら（計画の `"done": true`）、次を実行します。

```bash
bash bin/publish.sh
```

`bin/ingest.py --rebuild` でフィードを作り直し、`bin/validate.py` で検証してから、`data/` と `state/` に変更があるときだけ commit して `origin main` に push します。`plan.py` と `ingest.py` に `--publish-if-done` はありません。
