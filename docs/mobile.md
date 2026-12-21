# 在 iPhone 上使用 Personal OS

手机版在 Safari 里打开后可以安装到主屏幕。手机和 Mac 访问同一份计时状态和账本。手机支持开始、暂停、继续、保存、切换类别、补记、查看目标和统计、处理周期任务、写复盘及编辑配置。配置的完整编辑器使用 JSON，诗画开屏和备份恢复在 Mac 上使用。

手机网页的「设置」可以开启或关闭「跟随设备时区」，这项偏好与 Mac 同步。开启后，各设备按自己的本地时区显示「今天」和「本周」。

## 使用独立服务器

在已部署服务器的情况下，到 Mac 的「设置 → 手机访问 → 连接独立服务器」，输入 HTTPS 地址和服务器生成的配对信息。连接后在同一页面显示配对二维码，用 iPhone 扫码，并在 Safari 选择「分享 → 添加到主屏幕」。Mac 睡眠、关机或退出 Personal OS 时，服务器仍可接收手机的操作。iPhone 需能联网访问服务器，计时、记录和复盘保存在服务器工作区。

服务器端以专用非管理员用户运行 `personal_os/mobile_server.py --hosted`，仅监听本机，再由独立 HTTPS 入口转发。Linux 服务示例位于 `deploy/personal-os.service`。用相同的数据目录和服务用户执行 `python3 personal_os/mobile_server.py --hosted --pair` 可取得仅供本人使用的配对信息。桌面、网页 App 和计时快捷指令使用各自的配对码。初次迁移使用 `tools/export_hosted_workspace.py` 建立一致性快照，然后在空的服务器工作区导入 SQLite 数据和旧计时日志。

Mac 内置菜单栏计时器支持服务器。若还在使用独立的 SketchyBar 计时插件，切换后请改用 Personal OS 的窗口或内置菜单栏入口，确保新记录写到服务器工作区。

## 由 Mac 托管并安装到主屏幕

1. 在 Mac 上打开带手机版的 Personal OS，进入「设置 → 手机访问」，点击「开启手机访问」。
2. 在 Mac 和 iPhone 安装 [Tailscale](https://tailscale.com/download)，登录同一个私人网络。在 Mac 的终端运行以下命令。Mac 版如果没有配置命令行入口，打开 Tailscale 的设置启用 CLI，或把命令中的 `tailscale` 换成 `/Applications/Tailscale.app/Contents/MacOS/Tailscale`。首次使用 Serve 时，按终端提示开启 HTTPS。

   ```sh
   tailscale serve --bg 8765
   ```

3. 将命令返回的 HTTPS 地址粘贴到 Mac 的「手机访问」，点击「显示配对二维码」。用 iPhone 相机扫描，在 Safari 打开。
4. 在 Safari 选择「分享 → 添加到主屏幕」，如有「作为网页 App 打开」选项就保持开启。从主屏幕打开 Personal OS。如果主屏幕 App 再次要求配对，到 Mac 复制「应用配对码」，在 App 里粘贴一次。

使用手机版时，Mac 需要保持唤醒，Personal OS 需要保持运行。关掉主窗口仍可访问。开启后，Personal OS 下次启动会自动恢复手机访问。手机与 Mac 都需要连接到同一个 Tailscale 网络，也可以使用自己已有的私有 HTTPS 反向代理转发到 Mac 的 `127.0.0.1:8765`。手机断线时，计时按钮需要等连接恢复后再操作。

[Apple 主屏幕安装说明](https://support.apple.com/en-az/guide/iphone/iph42ab2f3a7/ios) · [Tailscale Serve 命令](https://tailscale.com/docs/reference/tailscale-cli/serve)

## 从操作按钮或锁屏计时

1. 在 iPhone 的「快捷指令」创建「Personal OS 计时」。
2. 添加「获取 URL 内容」，地址填当前手机版的 HTTPS 地址加 `/api/timer`。在动作详情里把方法设为 `POST`。
3. 在请求头添加 `Authorization`，值填 `Bearer ` 加上 Mac 上复制的「快捷指令配对码」。中间保留一个空格。
4. 请求体选择 `JSON`，添加一个「文本」字段。键填 `command`，值填 `toggle`。
5. 解锁运行一次，允许快捷指令访问该地址。在这条快捷指令的「详情 → 隐私」开启「允许锁定时运行」。支持操作按钮的机型可在「设置 → 操作按钮 → 快捷指令」选中它。支持自定义锁屏控件的系统可尝试将底部一个控件换成「快捷指令」，然后选中同一个指令。
6. 锁屏后执行两次，分别在 Mac 确认开始与保存结束。测试真正的免解锁时，让 Face ID 看不到你的脸。系统是否要求解锁取决于设备、iOS 版本和快捷指令权限。

`toggle` 在空闲时开始上次使用的类别，在计时或暂停时结束并保存。需要两个独立入口时，可分别用 `start` 和 `stop`。如果希望固定开始某类别，在 `start` 或 `toggle` 的 JSON 请求体中再添加文本字段 `category`，例如 `research`。Mac 上的快捷指令配对码仅能开始或结束计时。

开启「跟随设备时区」后，快捷指令可在请求体中用 `device_timezone` 传入地区时区，例如 `Europe/Berlin`。未提供时，由 Mac 托管的工作区使用 Mac 时区，独立服务器使用配置中的备用时区。

[Apple 快捷指令 API 设置](https://support.apple.com/en-lamr/guide/shortcuts/apd58d46713f/ios) · [锁定时运行权限](https://support.apple.com/en-by/guide/shortcuts/-apdfbdbd7123/ios) · [操作按钮设置](https://support.apple.com/guide/shortcuts/run-shortcuts-with-the-action-button-apdfea15680b/ios) · [锁屏控件设置](https://support.apple.com/en-euro/guide/iphone/iph4d0e6c351/27/ios/27)

## 从源码启动手机访问

```sh
python3 personal_os/mobile_server.py
```

在另一终端执行 `python3 personal_os/mobile_server.py --pair` 可查看两种配对码。只有需要撤销旧设备时才执行 `--rotate`，它会同时更换应用和快捷指令配对码。在 Mac 上可以通过 `http://127.0.0.1:8765` 预览。服务只监听本机回环地址，手机入口使用私人 HTTPS。

