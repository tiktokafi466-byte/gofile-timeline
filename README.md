# gofile timeline feed

X のタイムラインから、**gofile.io へのリンクがある日本語の投稿** を集め、既存の gofile フィードと重ならないものだけを `data/gofile-feed.json` に置きます。閲覧ページは同じ JSON を読みます。gofile.io のページもファイルも開きません。ログイン情報、トークン、Cookie は置いていません。

画面の操作は検索、並べ替え、本文コピー、タイトルコピー、X で開く、gofile を開く、です。投稿がまだ無いときは、収集が動くのを待つ案内を出します。

## 収集

スクリプトは X を呼びません。`bin/plan.py` が次の呼び出しを JSON で出し、外部の定期実行が X MCP で実行し、`bin/ingest.py` が結果を取り込みます。手順は [RUNBOOK.md](RUNBOOK.md) です。

1. 友人側フィード `friend_feed_url` を取得し、`state/friend_index.json` に id、`merged_ids`、正規化した gofile URL、正規化した本文を保存します。取得に失敗したときはキャッシュを使います。
2. `get_users_timeline` で設定したユーザー（初期値 `@kunmov7` / `2136489551401242624`）のタイムラインを読みます。`since_id` と `pagination_token` は `state/state.json` に残します。
3. タイムラインに出たアカウントの過去投稿は、設定で有効なときだけ `search_posts_all` で少しずつ集めます。
4. 日本語があり、展開済みの `gofile.io` / `www.gofile.io` URL がある投稿だけ残します。友人側と id、merged_ids、gofile URL、正規化本文のどれかが重なる投稿は入れません。同じ本文や同じ gofile URL は表示回数が多い方にまとめ、他の id は `merged_ids` に残します。

採用条件を満たしても、未成年・盗撮・不同意を示す語句に当たる投稿は本文を残しません。この除外は設定では外せません。

## ファイル

- `index.html` / `styles.css` / `app.js`: 閲覧ページ
- `bin/publish.sh`: フィードを作り直し、検証してから `data/` と `state/` を commit し、`origin main` に push します
- `config.json`: 友人フィード URL、タイムライン対象、予算、履歴収集
- `bin/plan.py`: 次の X 呼び出し
- `bin/ingest.py`: 結果の取り込みとフィード書き出し
- `bin/validate.py`: フィード仕様と友人側との非重複
- `data/gofile-feed.json`: 公開フィード
- `state/`: 収集状態

テストは `python3 -m unittest discover -s tests -v` です。検証は `python3 bin/validate.py` です。公開は GitHub Pages（`main` ブランチのルート）で、閲覧ページは https://burao-burao.github.io/gofile-timeline/ です。更新の反映は `bash bin/publish.sh` です。
