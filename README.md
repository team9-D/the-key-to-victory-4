# 致勝關鍵｜森林桌遊（真人跨裝置連線版）

以原本森林桌遊為基礎，支援單人電腦模式、同一裝置多人模式，以及 2～4 位真人玩家透過六位數房間代碼跨裝置連線。

## 專案檔案

- `app.py`：Flask + Flask-SocketIO 伺服器，管理房間、玩家回合及伺服器端遊戲狀態。
- `index.html`：遊戲介面、房間大廳、手牌及同步介面。
- `requirements.txt`：Flask、Flask-SocketIO、Eventlet 與 Gunicorn。

## Render 部署

請將以上三個檔案及本 README 放在 GitHub repository 根目錄，並建立 **Web Service**。

- Build Command：`pip install -r requirements.txt`
- Start Command：`gunicorn --worker-class eventlet -w 1 app:app`

請使用單一 worker。房間狀態目前保存在伺服器程序記憶體中，多 worker 會讓不同程序看到不同的房間資料。

## 本機執行

```bash
python -m venv .venv
# Windows PowerShell
.venv\\Scripts\\Activate.ps1
# macOS / Linux
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

開啟 `http://127.0.0.1:5000`。可使用不同瀏覽器或裝置連線到同一個可連通的伺服器位址測試。

## 真人多人遊玩

1. 選擇「多人連線」模式。
2. 房主輸入名稱、選擇角色並建立房間。
3. 分享六位數房間代碼，其他玩家輸入代碼加入。
4. 2～4 位真人玩家都連線後，由房主開始遊戲。
5. 玩家手牌及尚未公開的選牌只傳送給該玩家；回合結算後才公開結果。

## 已知限制

- 房間資料暫存在伺服器記憶體中；Render 重新部署、重啟或服務休眠後，未完成的房間可能消失。
- 若要支援多 worker、跨程序同步或長期保存房間，需要再加入 Redis 與持久化資料庫。
- 前端 Socket.IO 用戶端由 CDN 載入，使用時需能連線至 CDN。
