# playlist-transfer

SpotifyのプレイリストをYouTube Musicに転送するローカル実行のWebツールです。
YouTube Musicで曲を1曲ずつ検索して照合し、結果を確認してから新しいプレイリストとして作成します。

> **注意**: 個人利用を想定した非公式ツールです。SpotifyおよびGoogle/YouTubeとは無関係です。

## 特長

- Spotifyのプレイリストと「お気に入りの曲」を読み込み
- 曲名・アーティスト・再生時間から一致度を計算し、「一致 / 要確認 / 見つからない」に分類
- 作成前に候補を目視で確認し、選び直せる
- 他人のプレイリストは、テキスト貼り付けまたはCSVで取り込める
- サーバーは `127.0.0.1` のみで待ち受け(外部に公開されません)

## 必要なもの

- Python 3.10 以上
- Spotify Premium(開発モードのアプリ所有者に必要)
- YouTube Music アカウント

## セットアップ

### 1. Spotifyアプリを作る

1. [Spotify Developer Dashboard](https://developer.spotify.com/dashboard) でアプリを作成する
2. Redirect URI に `http://127.0.0.1:8000/callback` を登録する
3. `.env.example` を `.env` にコピーし、`SPOTIFY_CLIENT_ID` に Client ID を記入する

### 2. YouTube Musicの認証ファイルを作る

[ytmusicapi のドキュメント](https://ytmusicapi.readthedocs.io/) の Browser authentication に従い、
`browser.json` をこのフォルダに置きます。

```bash
ytmusicapi browser
```

### 3. 起動

```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

http://127.0.0.1:8000 を開き、「Spotifyに接続」を押します。

## 使い方

1. 左の一覧からプレイリストを選ぶと、YouTube Musicでの照合が始まる
2. 「要確認」「見つからない」の曲は、候補を選び直すか、チェックを外す
3. プレイリスト名と公開設定を決め、「YouTube Musicに作成」を押す

## 制限事項

- Spotifyの仕様(2026年2月〜)により、**自分が作成した、または共同編集中のプレイリストしか読み込めません**
- YouTube Musicの公式APIはないため、非公式の [ytmusicapi](https://github.com/sigma67/ytmusicapi) を使用しています。仕様変更で動かなくなる場合があります
- 照合は完全ではありません。作成前に確認してください

## セキュリティ

`browser.json` と `.spotify_token.json` はログイン情報を含みます。
注意して管理してください。

## 開発について

このツールは AIアシスタント Claude の支援を受けて作成しました。
設計、コードは Claude が生成したもので、動作の確認と公開は作者が行っています。
AIが生成したコードを含むため、不具合が生じる可能性があります。ご利用は自己責任でお願いします。

## ライセンス

MIT