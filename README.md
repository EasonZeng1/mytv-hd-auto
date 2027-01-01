# mytv 高清直播源自动更新仓库

配合 **mytv-android**（Android 6.0+，本配置按 3.0.0.252 验证）使用。
GitHub Actions 每天自动重新生成 `playlist.m3u`，电视盒子再定时从 CDN 拉取最新版。

## 频道结构

- 央视频道 18 个：CCTV-1～17 + CCTV-5+，主线路优先 1080p H.264 + AAC；CCTV-16 为稳定的 720p 主线路。
- 湖南卫视：主线路约 8.8 Mbps 1080p H.264 + **仅 MP2 立体声**（避开旧小米盒子默认选 AC3 导致无声的问题），另留一条 AAC 备用线。
- 其余 295 条卫视频道/地方台等来自 [vbskycn/iptv](https://github.com/vbskycn/iptv)（IPv4 远端源，本身约每 6 小时更新；数量随上游变动）。
- 每个重点频道在一个 M3U 清单里有主线路和备用线路；mytv 里只需选一个总源，不需要逐台设置。

## 每天自动做什么

工作流：[.github/workflows/update.yml](.github/workflows/update.yml)

- 定时：`cron: '17 20 * * *'`（UTC 20:17 = **北京时间次日 04:17**），也可在 Actions 页面手动点 **Run workflow**。
- 运行 `update_playlist.py`：
  1. 依次拉取 vbskycn/iptv 的三个 jsDelivr/gh-proxy 镜像，选用条目最多的最新版本，刷新其余卫视频道/地方台等；
  2. 对 43 条重点固定线路做真实分片探测：取 m3u8 → 下载一个 TS 分片 → ffmpeg 检查编码/分辨率/音轨/码率/速度；结果只写日志用于健康报告；
  3. 重点固定线路的条目、顺序永远不会被云端 runner 自动增删改；
  4. 如果 vbskycn 镜像暂时都取不到，或取到的非重点频道数比现有清单少（jsDelivr 不同节点缓存版本不一致），保留现有完整频道集合，不清空、不缩水；
  5. `playlist.m3u` 内容不变时工作流不产生提交，不会每天制造空提交。

### 关于固定线路的说明

重点频道的人工优选线路是“固定优先清单”，写在 `update_playlist.py` 顶部 `PINNED`。GitHub 的云端 runner 在中国大陆以外，实测它会对部分国内源报 ConnectTimeout、速度偏慢，甚至拿到测试彩条；与此同时电视盒子却能正常播放。因此**海外 runner 的探测结果不适合用来自动决定增删或替换重点线路**——它可能误删好线路、补进坏线路。所以脚本只把探测结果写进 Actions 日志供参考，重点线路保持人工审核；频道能自动更新的是 vbskycn 的其余卫视频道/地方台。若重点线路以后真的失效，修改 `PINNED` 并提交（或让助手重新筛选更新）即可；已有全局 8 秒断线重连与清单内备用线作为日常兜底。

## 部署到 GitHub（一次性）

1. 注册/登录 GitHub，新建一个 **Public** 仓库（例如 `mytv-hd-auto`，不要勾选 Add README/.gitignore，保持空仓库）。公开仓库的 Actions 免费，jsDelivr CDN 也能直接读取。
2. 把本目录全部文件推送到该仓库的 `main` 分支。本目录已经是带初始提交的 Git 仓库，只需添加远端并推送：

   ```bash
   git remote add origin https://github.com/<你的用户名>/<仓库名>.git
   git push -u origin main
   ```

   也可以直接在 GitHub 网页用 **Add file → Upload files** 上传，注意保留 `.github/workflows/update.yml` 的目录结构（网页如果无法拖入点开头目录，用 Git 命令推送最省事）。
3. 打开仓库 **Settings → Actions → General → Workflow permissions**，选择 **Read and write permissions** 并保存，否则工作流无法把更新后的 `playlist.m3u` 提交回仓库。
4. 打开仓库 **Actions** 页面，如提示启用工作流则点启用；点 **Update mytv HD playlist → Run workflow** 手动跑第一次，确认日志出现 `pinned health check` 且成功提交/报告 unchanged。
5. 你的播放列表订阅地址（二选一，优先 fastly）：

   ```text
   https://fastly.jsdelivr.net/gh/<你的用户名>/<仓库名>@main/playlist.m3u
   https://cdn.jsdelivr.net/gh/<你的用户名>/<仓库名>@main/playlist.m3u
   ```

   jsDelivr 对分支文件有缓存（通常几分钟到数小时，最长约 12 小时），每天更新节奏不受影响。

## 让 mytv 自动使用

在新的仓库已可用后，选一种方式：

- 在电脑浏览器打开 mytv 管理页 `http://<盒子IP>:10591` → 订阅源 → 添加远程源，名称例如「高清定制源·自动更新」，URL 填上面的 jsDelivr 地址；保存后选中它并「设为当前」。
- 建议把该远程源的 **自动刷新（autoRefresh）设为 6 小时**，mytv 会在后台/看电视时自动重新下载最新 M3U。
- 之前盒子里的本地「高清定制源(全套央视+FHD湖南)」可以保留作备用，它的内容与本仓库初始 `playlist.m3u` 相同。

## 本地测试

```bash
python -m pip install -r requirements.txt
python update_playlist.py
```

脚本只需 Python 3.10+ 和 `requests`、`imageio-ffmpeg`（后者自带 ffmpeg 可执行文件）。本机最终会打印每个重点频道主线路的探测结果；全部正常时不会改动 `playlist.m3u`。

## 注意

- 直播源是公开网络地址，受运营商、地区、时间影响，没有永久稳定保证；脚本只做自动化体检和补备选，不能保证每个台永远不出问题。
- 只把直播源和脚本放在这个公开仓库即可，不要提交任何账号密码、Cookie、令牌。
- 本仓库只负责自动下发 M3U；mytv 安装包请从其官方发布页获取。
