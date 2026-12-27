# gofile timeline feed

X のタイムライン・話題（検索の人気順）・最新（検索の新着順）から、**gofile.io へのリンクがある日本語の投稿** を集め、`data/gofile-feed.json` に置きます。友人側フィードとの重複除外は `exclude_friend_overlap` が true のときだけ行い、既定では除外しません。閲覧ページは同じ JSON を読みます。gofile.io のページもファイルも開きません。ログイン情報、トークン、Cookie は置いていません。

画面の操作は検索、並べ替え、本文コピー、タイトルコピー、X で開く、gofile を開く、です。投稿がまだ無いときは、収集が動くのを待つ案内を出します。

## 収集

スクリプトは X を呼びません。`bin/plan.py` が次の呼び出しを JSON で出し、外部の定期実行が X MCP で実行し、`bin/ingest.py` が結果を取り込みます。手順は [RUNBOOK.md](RUNBOOK.md) です。

1. 友人側フィード `friend_feed_url` を取得し、`state/friend_index.json` に id、`merged_ids`、正規化した gofile URL、正規化した本文を保存します。取得に失敗したときはキャッシュを使います。
2. `get_users_timeline` で設定したユーザー（初期値 `@kunmov7` / `2136489551401242624`）のタイムラインを読みます。`since_id` と `pagination_token` は `state/state.json` に残します。
3. タイムラインに出たアカウントの過去投稿は、設定で有効なときだけ `search_posts_all` で少しずつ集めます。
4. 毎回形（話題）と最新の `search_posts_all` も実行します。検索結果に entities が無い投稿は `get_posts_by_ids` で引き直します。
5. 日本語があり、展開済みの `gofile.io` / `www.gofile.io` URL がある投稿だけ残します。同じ本文かつ同じ gofile URL の投稿だけを表示回数が多い方にまとめ、他の id は `merged_ids` に残します。本文だけ同じでリンクが違う投稿はまとめません。
6. `bin/import_friend.py` は友人側の公開 JSON を読み取り専用で取得し、まだ無い投稿を取り込みます。未成年などの安全フィルタに当たる投稿は取り込みません。

採用条件を満たしても、未成年・盗撮・不同意を示す語句に当たる投稿は本文を残しません。この除外は設定では外せません。

## ファイル

- `index.html` / `styles.css` / `app.js`: 閲覧ページ
- `bin/publish.sh`: フィードを作り直し、検証してから `data/` と `state/` を commit し、`origin main` に push します
- `config.json`: 友人フィード URL、タイムライン対象、予算、履歴収集
- `bin/plan.py`: 次の X 呼び出し
- `bin/ingest.py`: 結果の取り込みとフィード書き出し
- `bin/validate.py`: フィード仕様の検証（友人側との重複除外がオフのときは、件数が友人側の件数を下回らないことも確認）
- `data/gofile-feed.json`: 公開フィード
- `state/`: 収集状態

テストは `python3 -m unittest discover -s tests -v` です。検証は `python3 bin/validate.py` です。公開は GitHub Pages（`main` ブランチのルート）で、閲覧ページは https://tiktokafi466-byte.github.io/gofile-timeline/ です。更新の反映は `bash bin/publish.sh` です。
