/* zh.js - 中文界面层（不修改原版英文文案，只做显示层替换）
 *
 * 启用方式：启动器给 webapp.py 传 N3_LANG=zh，主程序会执行
 *     document.documentElement.dataset.lang = "zh"; window.n3zh.apply();
 * 也可以直接在网址后加 ?lang=zh 打开浏览器预览。
 *
 * 只替换「整段文本完全等于词条」的文本节点，动态数字/日志/终端输出不动。
 */
(function () {
  "use strict";

  var ZH = {
    /* ---- 侧栏 / 页面 ---- */
    "Connection": "连接",
    "Sparrow2": "Sparrow2",
    "Goggles Stream": "眼镜串流",
    "Root Shell": "Root 终端",
    "Mods & UI": "Mod 与界面",
    "Logs": "日志",
    "Settings": "设置",
    "Device": "设备",
    "System": "系统",
    "Goggles control deck": "眼镜控制台",
    "Local-first control deck for DJI Goggles N3": "DJI Goggles N3 本地控制台",
    "Switch page": "切换页面",
    "navigate": "导航",
    "Command palette": "命令面板",
    "Search or run…": "搜索或执行…",
    "Search or run...": "搜索或执行…",
    "Show help": "查看帮助",
    "Close dialog": "关闭对话框",
    "close": "关闭",
    "Cancel": "取消",
    "Confirm": "确认",
    "Save": "保存",
    "Run": "运行",
    "Start": "开始",
    "Stop": "停止",
    "Check": "检查",
    "Probe": "探测",
    "Pull": "拉取",
    "Refresh": "刷新",
    "Refresh status": "刷新状态",
    "Reload": "重新载入",
    "Restore": "恢复",
    "Enable": "启用",
    "Install": "安装",
    "Remove": "卸载",
    "Copy": "复制",
    "Fullscreen": "全屏",
    "Auto-scroll": "自动滚动",
    "Got it": "知道了",

    /* ---- 连接页 ---- */
    "USB link, root session, ADB and stock-UI recovery.": "USB 链路、root 会话、ADB 与原厂界面恢复。",
    "USB device": "USB 设备",
    "USB DEVICE": "USB 设备",
    "ROOT": "ROOT",
    "Connected": "已连接",
    "Open": "已打开",
    "Online": "在线",
    "Offline": "离线",
    "Idle": "空闲",
    "Live": "直播中",
    "Stopped": "已停止",
    "Stock": "原厂",
    "Not installed": "未安装",
    "Alive": "运行中",
    "Not running": "未运行",
    "Not updated yet": "尚未更新",
    "Before you start": "开始之前",
    "Environment check": "环境检查",
    "First run": "首次运行",
    "First run: check the setup": "首次运行：检查环境",
    "Setup requirements:": "环境要求：",
    "Setup checklist": "启动检查清单",
    "Firmware": "固件",
    "Administrator": "管理员权限",
    "Tested on firmware 0900 only; 1300 is experimental. Close DJI Assistant 2 completely and run N3 ROOT as Administrator before Start root.":
      "仅在固件 0900 上验证过；1300 为实验性。请完全关闭 DJI Assistant 2，并以管理员身份运行 N3 ROOT 后再启动 root。",
    "Relaunch as administrator": "以管理员身份重启",
    "Close DJI Assistant 2": "关闭 DJI Assistant 2",
    "Start root": "启动 root",
    "Enable ADB": "开启 ADB",
    "Connect USB": "连接 USB",
    "USB-C data cable to the goggles.": "用 USB-C 数据线连接眼镜。",
    "Opens the uid 0 shell.": "打开 uid 0 终端。",
    "Device re-enumerates once.": "设备会重新枚举一次。",
    "Open E420Z": "打开 E420Z",
    "Mirror the goggles display.": "镜像眼镜画面。",
    "Links up": "连接数",
    "UI PID": "界面进程",
    "Mods installed": "已装 Mod",
    "Transport": "传输",
    "Theme": "主题",
    "Background": "背景",
    "Menu row": "菜单行",
    "Patched UI": "改动后界面",
    "UI process": "界面进程",
    "Links": "连接",
    "Link state, firmware and capability flags as structured data.": "以结构化的数据查看链路状态、固件与能力标记。",
    "No active session": "无活动会话",
    "This session": "本次会话",
    "Session only.": "仅本次会话有效。",

    /* ---- E420Z 实况 ---- */
    "Start live": "开始实况",
    "Start live to mirror the goggles display.": "点“开始实况”镜像眼镜画面。",
    "Live preview is off": "实况预览已关闭",
    "Live control": "实况控制",
    "Resolution": "分辨率",
    "Default live scale": "默认实况分辨率",
    "Preselected on E420Z.": "在 E420Z 页默认选中。",
    "Cursor": "光标",
    "Capture": "截屏",
    "Capture screen": "截取屏幕",
    "Screenshot": "截图",
    "Captures are saved on the goggles.": "截图保存在眼镜上。",
    "No screenshot yet": "还没有截图",
    "Record original": "录制原始画面",
    "FPS": "帧率",
    "Latency": "延迟",

    /* ---- PC → 眼镜 ---- */
    "PC → Goggles": "PC → 眼镜",
    "PC → goggles · 1080p60 hardware tunnel": "PC → 眼镜 · 1080p60 硬件隧道",
    "Hardware tunnel": "硬件隧道",
    "Start tunnel": "启动隧道",
    "Stop tunnel": "关闭隧道",
    "Start the tunnel to see device state.": "启动隧道后可查看设备状态。",
    "Codec": "编码",
    "Bitrate": "码率",
    "Target bitrate": "目标码率",
    "Actual bitrate": "实际码率",
    "Encoder": "编码器",
    "Decoder": "解码器",
    "Muxer": "封装",
    "Player": "播放器",
    "Frames": "帧数",
    "Frames sent": "已发帧数",
    "Dropped": "丢帧",
    "Drops": "丢帧",
    "Throughput": "吞吐",
    "Runtime": "运行状态",
    "Pipeline props": "管线属性",
    "Data source": "数据来源",

    /* ---- 眼镜串流 ---- */
    "Goggles encoder → this PC": "眼镜编码器 → 本机",
    "Start stream": "开始串流",
    "Stop stream": "停止串流",
    "Stream is off": "串流未开启",
    "Press Start stream to watch the goggles' encoder output.": "点“开始串流”观看眼镜编码器的输出。",
    "Stream error": "串流错误",
    "MOCK FEED · 1920×1080 · H.264 High": "模拟画面 · 1920×1080 · H.264 High",
    "Click to play": "点击播放",

    /* ---- Root 终端 ---- */
    "Commands run as uid 0": "命令以 uid 0 执行",
    "Command": "命令",
    "Quick commands": "快捷命令",
    "Console help": "终端帮助",
    "Filter lines": "过滤日志行",
    "Output": "输出",
    "No log output yet": "暂无日志输出",
    "Lines appear here as soon as the backend reports them.": "后端一有输出就会显示在这里。",
    "Inserts into the prompt. Nothing runs until you press Run.": "只填入输入框，按“运行”才真正执行。",
    "Nothing loaded yet": "尚未载入内容",
    "Hist": "历史",
    "History": "历史",

    /* ---- Mod / 界面 ---- */
    "No mods found": "未找到 mod",
    "Apply theme": "应用主题",
    "Risky": "有风险",
    "Danger": "危险",
    "Safe": "安全",
    "Experimental": "实验性",
    "Safety legend": "风险图例",
    "Read this": "必读",
    "Read-only": "只读",

    /* ---- Sparrow2 ---- */
    "Read-only radio inspection": "只读射频检查",
    "Subsystem overview and read-only interface": "子系统概览与只读接口",
    "Radio report": "射频报告",
    "Run report": "生成报告",
    "Radio binaries and device nodes present on the goggles.": "眼镜上现存的射频二进制与设备节点。",
    "Read-only commands accepted by the Sparrow2 console.": "Sparrow2 终端接受的只读命令。",
    "Tool inventory": "工具清单",
    "List tools": "列出工具",
    "Hard limits": "硬性限制",
    "Captured evidence and findings": "已采集的证据与结论",

    /* ---- 设置 ---- */
    "Preferences": "偏好设置",
    "Accent": "主题色",
    "Density": "密度",
    "Motion": "动效",
    "Safety key": "安全键",
    "Documentation": "文档",
    "Highlight colour across the deck.": "整个控制台的高亮色。",
    "Spacing of cards and controls.": "卡片与控件的间距。",
    "Transitions, count-ups and live effects.": "过渡动画、数字滚动与实况特效。",
    "Interface": "界面",
    "Device": "设备",
    "Web UI": "网页界面",
    "Backend": "后端",
    "Mode": "模式",
    "Session": "会话",

    /* ---- 安全提示 ---- */
    "Never write to": "绝不写入",
    "dm-verity mode 2 bricks the goggles": "dm-verity mode 2 会让眼镜变砖",
    "There is no known unbrick": "目前没有已知的救砖办法",
    "and restarts the goggles UI.": "并重启眼镜界面。",
    "Writes to": "写入",
    "This app only writes to": "本程序只写入",

    /* ---- 补：页面里的长句与状态词 ---- */
    "1080p60 hardware tunnel into the goggles video plane.": "1080p60 硬件隧道，直接送入眼镜视频层。",
    "Starting hardware tunnel...": "正在启动硬件隧道…",
    "Starting hardware tunnel…": "正在启动硬件隧道…",
    "sent this session": "本次已发送",
    "Switch to 1080p": "切换到 1080p",
    "Auto switches before Start and restores on Stop. Stop the tunnel to change manually.":
      "启动前自动切换分辨率，停止后自动恢复；要手动切换请先停止隧道。",
    "target 60": "目标 60",
    "NVENC → USB TCP 5572 → vc8000d → extra_blending. No JPEG, no fb_receiver, no extra copy. Measured 60.0 fps at 1080p. Power off the O4 air unit first: it shares the display sink and can hold a D-Log M colour mode.":
      "NVENC → USB TCP 5572 → vc8000d → extra_blending。不走 JPEG、不用 fb_receiver、不额外拷贝。实测 1080p 下 60.0 fps。请先关掉 O4 天空端：它和显示通路共用同一个 sink，可能保持 D-Log M 色彩模式。",
    "Auto (no -p)": "自动（不加 -p）",
    "Close DJI Assistant 2 first": "请先关闭 DJI Assistant 2",
    "No device": "未检测到设备",
    "Waiting for USB": "等待 USB",
    "Host not responding": "后端无响应",

    /* ---- 补：被标签拆开的句子与状态徽标 ---- */
    "Supported": "受支持",
    "Action needed": "需要处理",
    "Actions": "操作",
    "Tested on firmware": "已在固件",
    "only; 1300 is experimental. Close DJI Assistant 2 completely and run N3 ROOT as Administrator before Start root.":
      "上验证过；1300 为实验性。启动 root 前请完全关闭 DJI Assistant 2，并以管理员身份运行 N3 ROOT。",
    "The static 192.168.60.x fallback needs Windows elevation.": "192.168.60.x 静态兜底需要管理员权限。",
    "No USB interface 4 conflict.": "USB 接口 4 无冲突。",
    "Every action carries its safety level. Experimental and risky actions ask before they run.":
      "每个操作都标注了风险级别；实验性和有风险的操作会在执行前询问。",
    "3 of 4": "3 / 4"
  };

  /* 长句 / 带数字的文案：整段匹配替换 */
  var RULES = [
    [/^Firmware 0900 is the only tested build; 1300 is experimental; other builds are untested\.$/,
      "固件 0900 是唯一验证过的版本；1300 为实验性；其他版本未测试。"],
    [/^Close DJI Assistant 2 completely \(window, tray and background service\) before Start root\.$/,
      "启动 root 前请完全关闭 DJI Assistant 2（窗口、托盘和后台服务）。"],
    [/^Run N3 ROOT as Administrator so the static 192\.168\.60\.x fallback can be set\.$/,
      "以管理员身份运行 N3 ROOT，才能设置 192.168.60.x 静态兜底地址。"],
    [/^⚠? ?Currently not running as Administrator\.?$/,
      "⚠ 当前不是以管理员身份运行。"],
    [/^DJI Assistant 2 is running \((.*)\)\.$/,
      "DJI Assistant 2 正在运行（$1）。"],
    [/^If Start root fails, check the Connection page and the WEB log for the RCE diagnostic lines\.$/,
      "若启动 root 失败，请在“连接”页和 WEB 日志里查看 RCE 诊断信息。"],
    [/^(\d+) of (\d+)$/, "$1 / $2"],
    [/^(\d+) mods? installed$/, "已安装 $1 个 Mod"],
    [/^(.+) is experimental\.$/, "$1 为实验性。"],
    [/^Tested on firmware (.+)\.$/, "已在固件 $1 上测试。"]
  ];

  /* 小写兜底表：处理 CSS 里写成全大写的标签（TUNNEL / STARTING / PC DISPLAY） */
  var LOW = (function () {
    var m = {};
    for (var k in ZH) {
      if (!Object.prototype.hasOwnProperty.call(ZH, k)) continue;
      var lk = k.toLowerCase();
      if (!(lk in m)) m[lk] = ZH[k];
    }
    return m;
  })();

  var ATTRS = ["placeholder", "title", "aria-label"];
  var enabled = false;

  function want() {
    try {
      if (document.documentElement.dataset.lang === "zh") return true;
      if (location.search.indexOf("lang=zh") >= 0) return true;
      if (localStorage.getItem("n3.lang") === "zh") return true;
    } catch (e) { /* ignore */ }
    return false;
  }

  function norm(s) {
    return String(s).replace(/\s+/g, " ").trim();
  }

  function translateText(node) {
    var raw = node.nodeValue;
    if (!raw) return;
    var key = norm(raw);
    if (!key) return;
    var hit = ZH[key];
    if (!hit) hit = LOW[key.toLowerCase()];
    if (hit && hit !== key) {
      var lead = raw.match(/^\s*/)[0];
      var trail = raw.match(/\s*$/)[0];
      node.nodeValue = lead + hit + trail;
      return;
    }
    for (var i = 0; i < RULES.length; i++) {
      var re = RULES[i][0];
      if (re.test(key)) {
        var out = key.replace(re, RULES[i][1]);
        if (out !== key) {
          var l2 = raw.match(/^\s*/)[0], t2 = raw.match(/\s*$/)[0];
          node.nodeValue = l2 + out + t2;
        }
        return;
      }
    }
  }

  function walk(root) {
    if (!root) return;
    if (root.nodeType === 3) { translateText(root); return; }
    if (root.nodeType !== 1) return;
    var tag = root.tagName;
    if (tag === "SCRIPT" || tag === "STYLE" || tag === "CODE" || tag === "PRE") return;
    for (var a = 0; a < ATTRS.length; a++) {
      var attr = ATTRS[a];
      if (root.hasAttribute && root.hasAttribute(attr)) {
        var v = root.getAttribute(attr);
        var k = norm(v);
        if (ZH[k]) root.setAttribute(attr, ZH[k]);
      }
    }
    var kids = root.childNodes;
    for (var i = 0; i < kids.length; i++) walk(kids[i]);
  }

  var pending = false;
  function schedule() {
    if (pending) return;
    pending = true;
    setTimeout(function () { pending = false; try { walk(document.body); } catch (e) {} }, 120);
  }

  function apply() {
    if (!want()) return;
    enabled = true;
    walk(document.body);
    if (!window.__n3zhObs) {
      window.__n3zhObs = new MutationObserver(schedule);
      window.__n3zhObs.observe(document.documentElement, {
        childList: true, subtree: true, characterData: true
      });
    }
  }

  window.n3zh = { apply: apply, dict: ZH };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", apply);
  } else {
    apply();
  }
  /* 主程序可能在页面加载后才设置 data-lang，轮询几次兜底 */
  var tries = 0;
  var timer = setInterval(function () {
    if (enabled || tries++ > 40) { clearInterval(timer); return; }
    apply();
  }, 250);
})();
