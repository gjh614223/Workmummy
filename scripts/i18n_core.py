#!/usr/bin/env python3
"""workmummy 界面多语言支持（i18n）。

设计约束（事实边界）：
  * 源语言为简体中文（zh-CN），界面文案全部来自 model_deck.py；
  * 英文（en）提供全量译文；
  * 其他语言提供「主界面核心词条」译文，未覆盖词条按 en → zh-CN 顺序回退，
    并在设置页显示覆盖率标注；本模块不编造无法确认的专业术语译文；
  * 语言偏好持久化到 ~/.workbuddy/workmummy/ui-language.json；
  * 只翻译展示文案，不翻译模型名、版本号、路径、环境变量等技术数据。

切换语言时 model_deck 通过 apply 操作重绘控件，因此本模块保持无 GUI 依赖，
I18nStringVar 除外（仅在 model_deck 中被实例化）。
"""
from __future__ import annotations

import json
import os
import re
import tkinter as tk
from pathlib import Path
from typing import Any

LANG_CONFIG = Path.home() / ".workbuddy" / "workmummy" / "ui-language.json"

# (code, 母语名称, English name)。代码采用 ISO 639-1；繁体中文用 zh-TW。
LANGUAGES: tuple[tuple[str, str, str], ...] = (
    ("zh-CN", "简体中文", "Chinese (Simplified)"),
    ("en", "English", "English"),
    ("ja", "日本語", "Japanese"),
    ("ko", "한국어", "Korean"),
    ("fr", "Français", "French"),
    ("de", "Deutsch", "German"),
    ("es", "Español", "Spanish"),
    ("pt", "Português", "Portuguese"),
    ("ru", "Русский", "Russian"),
    ("it", "Italiano", "Italian"),
    ("ar", "العربية", "Arabic"),
    ("hi", "हिन्दी", "Hindi"),
    ("vi", "Tiếng Việt", "Vietnamese"),
    ("th", "ไทย", "Thai"),
    ("id", "Bahasa Indonesia", "Indonesian"),
    ("nl", "Nederlands", "Dutch"),
    ("pl", "Polski", "Polish"),
    ("tr", "Türkçe", "Turkish"),
    ("uk", "Українська", "Ukrainian"),
    ("zh-TW", "繁體中文", "Chinese (Traditional)"),
    ("sv", "Svenska", "Swedish"),
    ("da", "Dansk", "Danish"),
    ("fi", "Suomi", "Finnish"),
    ("no", "Norsk", "Norwegian"),
    ("cs", "Čeština", "Czech"),
    ("el", "Ελληνικά", "Greek"),
    ("he", "עברית", "Hebrew"),
    ("fa", "فارسی", "Persian"),
    ("ms", "Bahasa Melayu", "Malay"),
    ("ro", "Română", "Romanian"),
)

LANG_CODES = tuple(code for code, _native, _en in LANGUAGES)
_LANG_NAMES = {code: native for code, native, _en in LANGUAGES}

# 主界面核心词条（其余语言至少覆盖这些；顺序与 EN 全量词库一致）。
CORE_KEYS: tuple[str, ...] = (
    "设置", "硬件与匹配", "模型库与版本", "下载任务", "进行中", "已下载",
    "任务详情", "官方热门模型", "已安装与布置",
    "刷新", "显示悬浮猫", "当前选择", "下载所选版本", "设为主模型", "模型存储位置",
    "选择文件夹", "保存并生效", "打开该目录", "推理与随行助手", "保存设置",
    "重建桌面图标", "取消", "删除任务", "删除模型", "就绪", "检测中…", "加载中…",
    "尚未选择模型",
)

_EN: dict[str, str] = {
    # ---- 主界面框架 ----
    "workmummy": "workmummy",
    "  本地模型 · 查看 / 布置 / 配置 / 下载": "  Local models · view / deploy / configure / download",
    "硬件与匹配": "Hardware & Matching",
    "模型库与版本": "Library & Versions",
    "下载任务": "Downloads",
    "进行中": "In Progress",
    "已下载": "Downloaded",
    "任务详情": "Task Details",
    "官方热门模型": "Official Popular Models",
    "已安装与布置": "Installed & Deployment",
    "设置": "Settings",
    "刷新": "Refresh",
    "显示悬浮猫": "Show Cat",
    "当前选择": "Current Selection",
    "下载所选版本": "Download Selected",
    "设为主模型": "Set as Primary",
    "就绪": "Ready",
    "检测中…": "Detecting…",
    "读取中…": "Reading…",
    "加载中…": "Loading…",
    "正在刷新…": "Refreshing…",
    "尚未选择模型": "No model selected",
    "主模型：—  备用池：—": "Primary: —  Backup pool: —",

    # ---- 页签 1：硬件与匹配 ----
    "用途": "Use case",
    "按硬件匹配推荐": "Match by Hardware",
    "重新检测硬件": "Re-detect Hardware",
    "本机硬件": "Local Hardware",
    "项目": "Item",
    "数值": "Value",
    "探测状态": "Detection status",
    "正在检测本机硬件…": "Detecting local hardware…",
    "预算依据：": "Budget basis: ",
    "可用预算：": "Available budget: ",
    "尚未计算匹配预算。": "Matching budget not calculated yet.",
    "匹配结果": "Match Results",
    "匹配度": "Match",
    "推荐模型": "Recommended Model",
    "参数": "Params",
    "估算占用": "Est. Footprint",
    "推荐版本": "Recommended Version",
    "版本体积": "Version Size",
    "速度档位": "Speed Tier",
    "推理能力": "Reasoning",
    "视频/视觉": "Video / Vision",
    "本机状态": "Local Status",
    "匹配完成：": "Match complete: ",
    "全部匹配本机": "Match All to This Machine",
    "正在按硬件匹配…": "Matching by hardware…",
    "正在按硬件匹配模型…": "Matching models by hardware…",
    "正在将全部官方模型与本机硬件匹配…": "Matching all official models to local hardware…",
    "全部模型匹配完成：": "All models matched: ",
    "无匹配模型（可放宽筛选条件）": "No matching models (try relaxing filters)",
    "无法给出推荐：": "No recommendation available: ",
    "尚未点击「全部匹配本机」": "Click \"Match All to This Machine\" first",
    "硬件匹配失败": "Hardware match failed",
    "请先选择一条匹配结果": "Select a match result first",
    "请先在匹配结果中选择一条推荐": "Select a recommendation from the match results first",
    "调试 - 匹配结果": "Debug - Match Results",
    "最低配置(估)": "Min Spec (est.)",
    "体积(GB)": "Size (GB)",
    "参数规模": "Param Scale",
    "官方 Pulls": "Official Pulls",
    "勉强": "Marginal",
    "不足": "Insufficient",
    "通用对话": "General Chat",
    "中文任务": "Chinese Tasks",
    "代码开发": "Code Development",
    "深度推理": "Deep Reasoning",
    "图像理解": "Image Understanding",
    "轻量低配": "Lightweight / Low Spec",
    "（来自官方详情页 tag 表，非推断）\n视频剪辑能力：": "(From official detail tag table, not inferred)\nVideo editing: ",
    "  （vision=视觉理解，非视频剪辑）": "  (vision = image understanding, not video editing)",
    " —— 官方不发布评分，本工具不合成评分\n\n官方 Pulls：": " —— No official score is published; this tool does not synthesize one\n\nOfficial Pulls: ",
    " —— Ollama 官方标签体系中无此字段，vision 仅表示视觉理解，不代表视频剪辑\n综合能力评分：": " —— No such field in Ollama's official tag system; vision means image understanding, not video editing\nOverall score: ",
    "推理/视频列为本机选型表定性标注，非官方评分；Ollama 官方无视频剪辑字段，vision 仅表示图像理解。": "Reasoning/Video columns are qualitative notes for local selection, not official scores; Ollama has no video-editing field, and vision means image understanding only.",
    "官方未公开": "Not published officially",
    "未标注": "Unlabeled",
    "\n最低内存/显存（估算）：": "\nMin RAM / VRAM (est.): ",
    "\nCPU / 独显型号要求：": "\nCPU / discrete GPU requirement: ",
    "（官方未逐模型发布；Ollama 可在无独显时用系统内存推理）\n本机匹配：": "(Not published per model; Ollama can use system RAM without a discrete GPU)\nLocal match: ",
    "官方能力标签": "Official capability tags",
    "\n\n推理 / 能力（官方标签原文）：\n": "\n\nReasoning / capabilities (official tag text):\n",
    " · 推理": " · reasoning",
    " · 视频": " · video",

    # ---- 页签 2：模型库与版本 ----
    "官方模型家族": "Official Model Families",
    "家族": "Family",
    "正在加载官方模型库…": "Loading official model library…",
    "选择左侧模型家族以查看可用版本": "Select a family on the left to view versions",
    "可用版本（tag）": "Available Versions (tags)",
    "版本 Tag": "Version Tag",
    "体积": "Size",
    "发布时间": "Published",
    "标记": "Badge",
    "官方 latest": "Official latest",
    "官方版本": "Official Version",
    "查看官方版本": "View Official Versions",
    "下载当前版本": "Download Current",
    "查看导入状态": "View Import Status",
    "导入到模型库": "Import to Library",
    "导入状态": "Import Status",
    "尚无导入记录。": "No import records yet.",
    "选择版本": "Select Version",
    " 的官方版本…": " official versions…",
    "正在查询 ": "Querying ",
    "该模型的官方版本信息尚未加载完成，请稍后再试。": "Official version info for this model is not loaded yet. Try again shortly.",
    "请先选择一个模型。": "Select a model first.",
    "请先在左侧选择一个官方模型。": "Select an official model on the left first.",
    " \n\n数据来源：": " \n\nData source: ",
    "    来源：": "    Source: ",
    "\n\n官方公开版本（体积 / context / 输入模态）：\n": "\n\nOfficial public versions (size / context / input modality):\n",

    # ---- 页签 3：下载任务 ----
    "下载模型": "Download Model",
    "下载官方模型": "Download Official Model",
    "确认下载": "Confirm Download",
    "模型名称": "Model Name",
    " 个模型（来源：ollama.com/library）": " models (source: ollama.com/library)",
    "输入要下载的官方 tag（版本号）：": "Enter the official tag (version) to download: ",
    "\n下载会占用磁盘与带宽，是否继续？": "\nDownload uses disk space and bandwidth. Continue?",
    "已开始下载 ": "Started download: ",
    "已创建下载任务：": "Download task created: ",
    "无法开始下载": "Cannot Start Download",
    "下载所选模型": "Download Selected Model",
    "下载推荐版本": "Download Recommended",
    "暂停 / 继续  Ctrl+P": "Pause / Resume  Ctrl+P",
    "取消  Ctrl+K": "Cancel  Ctrl+K",
    "删除任务  Delete": "Delete Task  Delete",
    "重新下载": "Redownload",
    "安装所选到 WorkBuddy": "Install Selected to WorkBuddy",
    "下载当前版本  Ctrl+D": "Download Current  Ctrl+D",
    "下载所选模型  Ctrl+D": "Download Selected  Ctrl+D",
    "下载推荐版本  Ctrl+D": "Download Recommended  Ctrl+D",
    "当前页签没有可下载项": "Nothing to download in this tab",
    "请先选择要下载的模型版本": "Select a model version to download first",
    "请先选择或填写保存目录": "Select or enter a save directory first",
    "请先选择一个下载任务": "Select a download task first",
    "请先选择一个已完成的下载任务": "Select a completed download task first",
    "未选择任务": "No task selected",
    "确认取消当前下载任务？": "Cancel the current download task?",
    "已取消该任务": "Task cancelled",
    "已暂停该任务": "Task paused",
    " 无法暂停或继续": " cannot pause or resume",
    "该任务已完成，无需暂停": "Task already completed; nothing to pause",
    "任务不存在": "Task not found",
    "确认从列表删除任务 ": "Delete task from list: ",
    "？\n只会移除任务记录，不会删除已下载的模型文件。": "?\nOnly the task record is removed; downloaded model files are kept.",
    "已删除任务记录：": "Task record deleted: ",
    "删除任务": "Delete Task",
    "重试": "Retry",
    "暂停": "Pause",
    "继续": "Resume",
    "取消": "Cancel",
    "状态": "Status",
    "进度": "Progress",
    "速度": "Speed",
    "剩余": "Remaining",
    "体积": "Size",
    "时间": "Time",
    "任务": "Task",
    "操作": "Action",
    " 失败：": " failed: ",
    "未知错误": "Unknown error",
    "失败": "Failed",
    "完成": "Complete",
    "等待": "Queued",
    "运行": "Running",
    "已取消": "Cancelled",
    "已匹配 ": "Matched ",
    " 个模型：": " models: ",
    " 条推荐（": " recommendations (",
    "当前状态 ": "Current status ",
    "将下载 ": "Will download ",
    "：体积 ": ": size ",
    "；输入 ": "; input ",
    " · 约 ": " · approx. ",
    "（约 ": "(approx. ",
    "已写入": "Written",
    "未写入": "Not written",
    "安装失败：": "Install failed: ",
    " 安装失败：": " Install failed: ",
    " 已安装到 WorkBuddy": " installed to WorkBuddy",
    "只有下载完成的任务才能安装到 WorkBuddy": "Only completed downloads can be installed to WorkBuddy",
    " 到 WorkBuddy 并验证调用…": " to WorkBuddy and verifying invocation…",
    " 安装完成，模型库已更新；WorkBuddy 界面需重启后显示新模型。调用验证": " installed. Model library updated; restart WorkBuddy UI to see it. Invocation check: ",
    "；调用验证：": "; invocation check: ",
    "通过": "Passed",
    "未通过": "Failed",
    "清除": "Clear",

    # ---- 页签 4：官方热门模型 ----
    "筛选与排序（数据来自 Ollama 官方公开渠道）": "Filter & Sort (data from Ollama official public channels)",
    "官方目录已加载：": "Official catalog loaded: ",
    "正在读取 Ollama 官方公开模型目录…": "Reading Ollama's official public model catalog…",
    "刷新官方数据": "Refresh Official Data",
    "官方模型列表": "Official Model List",
    "搜索": "Search",
    "排序": "Sort",
    "降序": "Descending",
    "关键词": "Keyword",
    "仅看已安装": "Installed Only",
    "本机匹配": "Local Match",
    "上一页": "Prev",
    "下一页": "Next",
    "选择模型查看官方公开详情": "Select a model to view official public details",
    "最低配置(估)": "Min Spec (est.)",
    "无法估算": "Cannot estimate",
    "模型详情（官方公开字段 + 本机估算）": "Model Details (official public fields + local estimates)",
    "模型家族：": "Family: ",
    "主模型：": "Primary: ",
    "备用池": "Backup Pool",
    "    备用池（": "    Backup pool (",
    "\n\n上下文长度：": "\n\nContext length: ",
    "\n\n导入状态：\n": "\n\nImport status:\n",
    "\n\n官方公开版本（体积 / context / 输入模态）：\n": "\n\nOfficial public versions (size / context / input modality):\n",
    "暂无数据": "No data",
    "无结果": "No results",
    "已安装": "Installed",
    "未安装": "Not installed",
    "可安装": "Available",
    "拉取官方公开目录（后台线程）。": "Fetching the official public catalog (background thread).",
    "官方目录读取失败：": "Failed to read official catalog: ",
    " 个模型：": " models: ",
    "  （官方详情页暂不可用）": "  (official detail page unavailable)",
    "  • 尚未导入到任何目标": "  • Not imported to any target",
    "    ⚠ 两个来源不一致，请确认以哪个为准": "    ⚠ Two sources disagree; confirm which to use",
    "\n能力 / Pulls 来源：": "\nCapabilities / Pulls source: ",
    " —— 官方不发布评分，本工具不合成评分\n\n官方 Pulls：": " —— No official score is published; this tool does not synthesize one\n\nOfficial Pulls: ",
    "官方 Pulls": "Official Pulls",
    "下载所选模型": "Download Selected Model",
    "导入到模型库": "Import to Library",
    "选择左侧模型家族以查看可用版本": "Select a model family on the left to view versions",
    "全部匹配本机": "Match All to This Machine",
    "最低配置为工程估算（非官方发布）；点击「全部匹配本机」计算全部模型。": "Minimum specs are engineering estimates (not official). Click \"Match All to This Machine\" to compute all models.",
    "视频/视觉": "Video / Vision",
    "推理能力": "Reasoning",
    "官方能力标签": "Official capability tags",
    "官方未公开": "Not published officially",

    # ---- 页签 5：已安装与布置 ----
    "已安装模型": "Installed Models",
    "已安装模型（已加入 WorkBuddy 清单）": "Installed (in WorkBuddy list)",
    "未安装（已下载，未加入 WorkBuddy 清单）": "Not installed (downloaded, not in WorkBuddy list)",
    "加入 WorkBuddy 模型清单": "Add to WorkBuddy Model List",
    "已安装 ": "Installed ",
    " · 未安装 ": " · Not installed ",
    "请先选择一个未安装模型": "Select a not-installed model first",
    "模型名缺少 tag，无法导入：": "Model name has no tag; cannot import: ",
    "已在 WorkBuddy 清单中，已刷新列表": " is already in the WorkBuddy list; list refreshed",
    "打开模型目录": "Open Model Folder",
    "加入备用池": "Add to Backup Pool",
    "移出备用池": "Remove from Backup Pool",
    "布置角色": "Deployment Role",
    "导入到": "Import to",
    "导入到模型库": "Import to Library",
    "请先选择要操作的已安装模型": "Select an installed model to operate on first",
    "删除模型": "Delete Model",
    "删除模型  Delete": "Delete Model  Delete",
    "设为主模型": "Set as Primary",
    "WorkBuddy 模型库：": "WorkBuddy model library: ",
    "？\n本地权重文件将被移除，操作不可撤销。": "?\nLocal weight files will be removed. This cannot be undone.",
    "正在删除 ": "Deleting ",
    "未找到模型目录": "Model directory not found",
    "打开失败：": "Open failed: ",
    "本机尚未安装 ": "Not installed locally: ",
    " 的任何版本，请先下载。": " any version. Download first.",
    "请先在右侧选择要使用的版本": "Select a version to use on the right first",

    # ---- 页签 6：设置 ----
    "模型存储位置": "Model Storage",
    "当前生效目录：": "Active directory: ",
    "新目录：": "New directory: ",
    "选择文件夹": "Browse",
    "保存并生效": "Save & Apply",
    "打开该目录": "Open Folder",
    "存储目录": "Storage directory",
    "推理与随行助手": "Inference & Companion",
    "推理超时（秒）：": "Inference timeout (s): ",
    "并发模型数：": "Concurrent models: ",
    "🐱 悬浮助手随系统启动": "🐱 Start Companion Cat at login",
    "保存设置": "Save Settings",
    "重建桌面图标": "Rebuild Desktop Shortcut",
    "正在重建桌面图标…": "Rebuilding desktop shortcut…",
    "已启动悬浮助手": "Companion cat started",
    "悬浮助手启动失败：": "Failed to start companion cat: ",
    "未找到悬浮助手脚本": "Companion script not found",
    "悬浮助手随系统启动": "Start companion at login",
    "超时与并发数必须是整数": "Timeout and concurrency must be integers",
    "超时需 ≥10 秒，并发数需在 1–16 之间": "Timeout must be ≥10 s; concurrency must be between 1 and 16",
    "（待重启 Ollama 生效）": "(takes effect after restarting Ollama)",
    "说明：存储目录写入用户环境变量 OLLAMA_MODELS 与 workmummy 配置；Ollama 需重启后才会读取新目录。桌面图标指向本 workmummy 主窗口，双击即可再次打开。": "Note: the storage directory is written to the user environment variable OLLAMA_MODELS and the workmummy config. Ollama reads the new directory only after a restart. The desktop shortcut points to this workmummy window; double-click it to reopen.",
    "环境变量 ": "Environment variable ",
    "Ollama 桌面设置 ": "Ollama desktop settings ",
    "界面语言 / Interface Language": "Interface Language",
    "语言：": "Language: ",
    "页面语言": "Interface Language",
    "语言偏好已保存，界面同步更新。": "Language preference saved; interface updated.",
    "应用语言": "Apply Language",
    "当前语言覆盖：": "Current language coverage: ",
    "（完整翻译）": "(complete)",
    "（核心词条，其余回退英文）": "(core entries; others fall back to English)",
    "翻译覆盖": "Translation coverage",

    # ---- 杂项 / 状态 ----
    "模型": "Model",
    "家族": "Family",
    "无": "None",
    "未知": "Unknown",
    "数值": "Value",
    "项目": "Item",
    "标记": "Badge",
    "查询": "Query",
    "安装": "Install",
    "下载模型": "Download Model",
    "推荐": "Recommended",
    "说明": "Note",
    "排序": "Sort",
    "搜索": "Search",
    "正在": "Loading",

    # ---- 补齐：拆分文案 / 表头 / 状态 ----
    " 个": " items",
    "可用": "Available",
    "上下文": "Context",
    "主模型": "Primary",
    "未计算": "Not calculated",
    "修改时间": "Modified",
    "刷新列表": "Refresh List",
    "取消下载": "Cancel Download",
    "官方更新": "Official Update",
    "已打开 ": "Opened ",
    "模型家族": "Model Family",
    "硬件匹配": "Hardware Match",
    "自动安装": "Auto Install",
    "加载官方库": "Load Official Library",
    "导入模型库": "Import to Library",
    "正在下载 ": "Downloading ",
    "确认删除 ": "Confirm delete ",
    "\n估算口径：": "\nEstimation basis: ",
    "\n参数规模：": "\nParameter scale: ",
    "\n官方描述：": "\nOfficial description: ",
    "\n本机状态：": "\nLocal status: ",
    "全显存依据：": "Full VRAM basis: ",
    "将下载模型 ": "Will download model ",
    "搜索模型家族": "Search model families",
    "请先选择模型": "Select a model first",
    "选为当前版本": "Set as current version",
    "\n\n数据来源：": "\n\nData source: ",
    "\n全显存预算：": "\nFull VRAM budget: ",
    "\u3000\u3000官方更新：": "　　Official update: ",
    "\u3000\u3000精确时间：": "　　Exact time: ",
    "。\n匹配依据：": ".\nMatch basis: ",
    "尚未设置存储目录": "Storage directory not set",
    "已重新开始下载 ": "Restarted download: ",
    "选择模型保存目录": "Choose Model Storage Directory",
    "；本机可用预算 ": "; local available budget ",
    "下载并选用推荐版本": "Download & Use Recommended",
    "正在重新检测硬件…": "Re-detecting hardware…",
    "请先选择要删除的下载任务": "Select a download task to delete first",
    " · 已安装到 WorkBuddy": " · installed to WorkBuddy",
    "\n输入要下载的官方 tag（版本号）：": "\nEnter the official tag (version) to download: ",
    "。\n下载会占用磁盘空间与带宽，是否继续？": ".\nDownload uses disk space and bandwidth. Continue?",
    "官方模型目录尚未加载完成，请稍后再点匹配": "Official catalog is still loading; try matching again shortly",
    "更新完成状态；仅影响已勾选时的图标颜色。": "Updates completion status; only affects the icon color when checked.",
    "后台执行 func，结果经事件队列回到主线程。": "Runs func in the background; results return to the main thread via the event queue.",
    "下载完成后安装到 WorkBuddy 并验证调用": "Install to WorkBuddy after download and verify invocation",
    "若已有同名窗口在运行，则把它前置并返回 True。": "If a window with the same name is already running, bring it to the front and return True.",
    "给窗口套上桌面同款图标；图标缺失时静默跳过，不影响启动。": "Applies the desktop icon to the window; silently skips if missing so startup is unaffected.",
    "请在「下载任务」或「已安装与布置」页签使用 Delete": "Use Delete on the Downloads or Installed & Deployment tab",
    "响应悬浮猫的「打开下载管理」请求（已有窗口时切换页签并置前）。": "Handles the companion cat's \"open download manager\" request (switches tab and raises an existing window).",
    "自绘勾选图标，避免 ttk.Checkbutton 在 Windows 原生主题下无法改色。": "Draws the check icon manually because ttk.Checkbutton cannot be recolored under the native Windows theme.",
}

# 其他语言：主界面核心词条。键顺序与 CORE_KEYS 完全一致。
_CORE_TABLES: dict[str, tuple[str, ...]] = {
    "ja": (
        "設定", "ハードウェアとマッチング", "モデルライブラリとバージョン", "ダウンロード", "公式人気モデル", "インストール済みと配置",
        "更新", "猫を表示", "現在の選択", "選択したバージョンをダウンロード", "プライマリに設定", "モデルの保存先",
        "フォルダーを選択", "保存して適用", "このフォルダーを開く", "推論とコンパニオン", "設定を保存",
        "デスクトップアイコンを再作成", "キャンセル", "タスクを削除", "モデルを削除", "準備完了", "検出中…", "読み込み中…",
        "モデルが選択されていません",
    ),
    "ko": (
        "설정", "하드웨어 및 매칭", "모델 라이브러리 및 버전", "다운로드", "공식 인기 모델", "설치 및 배치",
        "새로고침", "고양이 표시", "현재 선택", "선택한 버전 다운로드", "주 모델로 설정", "모델 저장 위치",
        "폴더 선택", "저장 및 적용", "폴더 열기", "추론 및 동반자", "설정 저장",
        "바탕화면 아이콘 다시 만들기", "취소", "작업 삭제", "모델 삭제", "준비됨", "감지 중…", "불러오는 중…",
        "모델이 선택되지 않았습니다",
    ),
    "fr": (
        "Paramètres", "Matériel et correspondance", "Bibliothèque et versions", "Téléchargements", "Modèles populaires officiels", "Installés et déploiement",
        "Actualiser", "Afficher le chat", "Sélection actuelle", "Télécharger la version sélectionnée", "Définir comme principal", "Emplacement des modèles",
        "Choisir un dossier", "Enregistrer et appliquer", "Ouvrir ce dossier", "Inférence et assistant", "Enregistrer les paramètres",
        "Recréer l'icône du bureau", "Annuler", "Supprimer la tâche", "Supprimer le modèle", "Prêt", "Détection…", "Chargement…",
        "Aucun modèle sélectionné",
    ),
    "de": (
        "Einstellungen", "Hardware & Zuordnung", "Modellbibliothek & Versionen", "Downloads", "Offizielle beliebte Modelle", "Installiert & Bereitstellung",
        "Aktualisieren", "Katze anzeigen", "Aktuelle Auswahl", "Ausgewählte Version herunterladen", "Als Hauptmodell festlegen", "Modellspeicherort",
        "Ordner auswählen", "Speichern & anwenden", "Ordner öffnen", "Inferenz & Begleiter", "Einstellungen speichern",
        "Desktop-Symbol neu erstellen", "Abbrechen", "Aufgabe löschen", "Modell löschen", "Bereit", "Erkennung…", "Lädt…",
        "Kein Modell ausgewählt",
    ),
    "es": (
        "Configuración", "Hardware y coincidencia", "Biblioteca y versiones", "Descargas", "Modelos populares oficiales", "Instalados y despliegue",
        "Actualizar", "Mostrar gato", "Selección actual", "Descargar versión seleccionada", "Establecer como principal", "Ubicación de modelos",
        "Elegir carpeta", "Guardar y aplicar", "Abrir esta carpeta", "Inferencia y asistente", "Guardar configuración",
        "Recrear icono de escritorio", "Cancelar", "Eliminar tarea", "Eliminar modelo", "Listo", "Detectando…", "Cargando…",
        "Ningún modelo seleccionado",
    ),
    "pt": (
        "Configurações", "Hardware e correspondência", "Biblioteca e versões", "Downloads", "Modelos populares oficiais", "Instalados e implantação",
        "Atualizar", "Mostrar gato", "Seleção atual", "Baixar versão selecionada", "Definir como principal", "Local de armazenamento",
        "Escolher pasta", "Salvar e aplicar", "Abrir esta pasta", "Inferência e assistente", "Salvar configurações",
        "Recriar ícone da área de trabalho", "Cancelar", "Excluir tarefa", "Excluir modelo", "Pronto", "Detectando…", "Carregando…",
        "Nenhum modelo selecionado",
    ),
    "ru": (
        "Настройки", "Оборудование и подбор", "Библиотека и версии", "Загрузки", "Популярные официальные модели", "Установленные и развёртывание",
        "Обновить", "Показать кота", "Текущий выбор", "Скачать выбранную версию", "Назначить основной", "Папка моделей",
        "Выбрать папку", "Сохранить и применить", "Открыть папку", "Вывод и помощник", "Сохранить настройки",
        "Восстановить значок на рабочем столе", "Отмена", "Удалить задачу", "Удалить модель", "Готово", "Определение…", "Загрузка…",
        "Модель не выбрана",
    ),
    "it": (
        "Impostazioni", "Hardware e corrispondenza", "Libreria e versioni", "Download", "Modelli popolari ufficiali", "Installati e distribuzione",
        "Aggiorna", "Mostra gatto", "Selezione attuale", "Scarica la versione selezionata", "Imposta come principale", "Posizione modelli",
        "Scegli cartella", "Salva e applica", "Apri cartella", "Inferenza e assistente", "Salva impostazioni",
        "Ricrea icona del desktop", "Annulla", "Elimina attività", "Elimina modello", "Pronto", "Rilevamento…", "Caricamento…",
        "Nessun modello selezionato",
    ),
    "ar": (
        "الإعدادات", "الأجهزة والمطابقة", "مكتبة النماذج والإصدارات", "التنزيلات", "النماذج الرسمية الشائعة", "المثبتة والنشر",
        "تحديث", "إظهار القط", "التحديد الحالي", "تنزيل الإصدار المحدد", "تعيين كنموذج أساسي", "موقع تخزين النماذج",
        "اختيار مجلد", "حفظ وتطبيق", "فتح هذا المجلد", "الاستدلال والمساعد", "حفظ الإعدادات",
        "إعادة إنشاء أيقونة سطح المكتب", "إلغاء", "حذف المهمة", "حذف النموذج", "جاهز", "جارٍ الكشف…", "جارٍ التحميل…",
        "لم يتم تحديد نموذج",
    ),
    "hi": (
        "सेटिंग्स", "हार्डवेयर और मिलान", "मॉडल लाइब्रेरी और संस्करण", "डाउनलोड", "आधिकारिक लोकप्रिय मॉडल", "इंस्टॉल और तैनाती",
        "रिफ्रेश", "बिल्ली दिखाएँ", "वर्तमान चयन", "चुना गया संस्करण डाउनलोड करें", "मुख्य मॉडल बनाएँ", "मॉडल संग्रहण स्थान",
        "फ़ोल्डर चुनें", "सहेजें और लागू करें", "यह फ़ोल्डर खोलें", "अनुमान और सहायक", "सेटिंग्स सहेजें",
        "डेस्कटॉप आइकन फिर बनाएँ", "रद्द करें", "कार्य हटाएँ", "मॉडल हटाएँ", "तैयार", "पता लगा रहा है…", "लोड हो रहा है…",
        "कोई मॉडल चयनित नहीं",
    ),
    "vi": (
        "Cài đặt", "Phần cứng và đối chiếu", "Thư viện và phiên bản", "Tải xuống", "Mô hình phổ biến chính thức", "Đã cài đặt và triển khai",
        "Làm mới", "Hiện mèo", "Lựa chọn hiện tại", "Tải phiên bản đã chọn", "Đặt làm mô hình chính", "Vị trí lưu mô hình",
        "Chọn thư mục", "Lưu và áp dụng", "Mở thư mục này", "Suy luận và trợ lý", "Lưu cài đặt",
        "Tạo lại biểu tượng màn hình", "Hủy", "Xóa tác vụ", "Xóa mô hình", "Sẵn sàng", "Đang dò…", "Đang tải…",
        "Chưa chọn mô hình",
    ),
    "th": (
        "การตั้งค่า", "ฮาร์ดแวร์และการจับคู่", "คลังโมเดลและเวอร์ชัน", "การดาวน์โหลด", "โมเดลยอดนิยมทางการ", "ที่ติดตั้งและการใช้งาน",
        "รีเฟรช", "แสดงแมว", "การเลือกปัจจุบัน", "ดาวน์โหลดเวอร์ชันที่เลือก", "ตั้งเป็นโมเดลหลัก", "ตำแหน่งจัดเก็บโมเดล",
        "เลือกโฟลเดอร์", "บันทึกและใช้", "เปิดโฟลเดอร์นี้", "การอนุมานและผู้ช่วย", "บันทึกการตั้งค่า",
        "สร้างไอคอนเดสก์ท็อปใหม่", "ยกเลิก", "ลบงาน", "ลบโมเดล", "พร้อม", "กำลังตรวจจับ…", "กำลังโหลด…",
        "ยังไม่ได้เลือกโมเดล",
    ),
    "id": (
        "Pengaturan", "Perangkat keras & pencocokan", "Pustaka & versi model", "Unduhan", "Model populer resmi", "Terpasang & penempatan",
        "Segarkan", "Tampilkan kucing", "Pilihan saat ini", "Unduh versi terpilih", "Jadikan model utama", "Lokasi penyimpanan model",
        "Pilih folder", "Simpan & terapkan", "Buka folder ini", "Inferensi & asisten", "Simpan pengaturan",
        "Buat ulang ikon desktop", "Batal", "Hapus tugas", "Hapus model", "Siap", "Mendeteksi…", "Memuat…",
        "Belum ada model yang dipilih",
    ),
    "nl": (
        "Instellingen", "Hardware & matching", "Modelbibliotheek & versies", "Downloads", "Officiële populaire modellen", "Geïnstalleerd & plaatsing",
        "Vernieuwen", "Kat tonen", "Huidige selectie", "Geselecteerde versie downloaden", "Als hoofdmodel instellen", "Modelopslaglocatie",
        "Map kiezen", "Opslaan en toepassen", "Deze map openen", "Inferentie & assistent", "Instellingen opslaan",
        "Bureaubladpictogram opnieuw maken", "Annuleren", "Taak verwijderen", "Model verwijderen", "Gereed", "Detecteren…", "Laden…",
        "Geen model geselecteerd",
    ),
    "pl": (
        "Ustawienia", "Sprzęt i dopasowanie", "Biblioteka i wersje modeli", "Pobrane", "Oficjalne popularne modele", "Zainstalowane i wdrożenie",
        "Odśwież", "Pokaż kota", "Bieżący wybór", "Pobierz wybraną wersję", "Ustaw jako główny", "Lokalizacja modeli",
        "Wybierz folder", "Zapisz i zastosuj", "Otwórz ten folder", "Wnioskowanie i asystent", "Zapisz ustawienia",
        "Odtwórz ikonę pulpitu", "Anuluj", "Usuń zadanie", "Usuń model", "Gotowe", "Wykrywanie…", "Ładowanie…",
        "Nie wybrano modelu",
    ),
    "tr": (
        "Ayarlar", "Donanım ve eşleştirme", "Model kütüphanesi ve sürümler", "İndirmeler", "Resmî popüler modeller", "Kurulu ve dağıtım",
        "Yenile", "Kediyi göster", "Geçerli seçim", "Seçilen sürümü indir", "Ana model yap", "Model saklama konumu",
        "Klasör seç", "Kaydet ve uygula", "Bu klasörü aç", "Çıkarım ve yardımcı", "Ayarları kaydet",
        "Masaüstü simgesini yeniden oluştur", "İptal", "Görevi sil", "Modeli sil", "Hazır", "Algılanıyor…", "Yükleniyor…",
        "Model seçilmedi",
    ),
    "uk": (
        "Налаштування", "Обладнання та підбір", "Бібліотека та версії моделей", "Завантаження", "Популярні офіційні моделі", "Встановлені та розгортання",
        "Оновити", "Показати кота", "Поточний вибір", "Завантажити обрану версію", "Призначити основною", "Папка моделей",
        "Вибрати папку", "Зберегти й застосувати", "Відкрити папку", "Висновок і помічник", "Зберегти налаштування",
        "Відновити значок на робочому столі", "Скасувати", "Видалити завдання", "Видалити модель", "Готово", "Визначення…", "Завантаження…",
        "Модель не обрано",
    ),
    "zh-TW": (
        "設定", "硬體與比對", "模型庫與版本", "下載任務", "官方熱門模型", "已安裝與布置",
        "重新整理", "顯示懸浮貓", "目前選擇", "下載所選版本", "設為主模型", "模型儲存位置",
        "選擇資料夾", "儲存並生效", "開啟該目錄", "推理與随行助手", "儲存設定",
        "重建桌面圖示", "取消", "刪除任務", "刪除模型", "就緒", "偵測中…", "載入中…",
        "尚未選擇模型",
    ),
    "sv": (
        "Inställningar", "Maskinvara & matchning", "Modellbibliotek & versioner", "Nedladdningar", "Officiella populära modeller", "Installerade & distribution",
        "Uppdatera", "Visa katten", "Nuvarande val", "Ladda ner vald version", "Ange som primär", "Modellagring",
        "Välj mapp", "Spara och tillämpa", "Öppna mappen", "Inferens & assistent", "Spara inställningar",
        "Återskapa skrivbordsikon", "Avbryt", "Ta bort uppgift", "Ta bort modell", "Redo", "Identifierar…", "Laddar…",
        "Ingen modell vald",
    ),
    "cs": (
        "Nastavení", "Hardware a porovnání", "Knihovna a verze modelů", "Stahování", "Oficiální oblíbené modely", "Nainstalované a nasazení",
        "Obnovit", "Zobrazit kočku", "Aktuální výběr", "Stáhnout vybranou verzi", "Nastavit jako hlavní", "Umístění modelů",
        "Vybrat složku", "Uložit a použít", "Otevřít složku", "Inference a asistent", "Uložit nastavení",
        "Obnovit ikonu na ploše", "Zrušit", "Odstranit úlohu", "Odstranit model", "Připraveno", "Detekce…", "Načítání…",
        "Žádný model není vybrán",
    ),
}

TRANSLATIONS: dict[str, dict[str, str]] = {
    "zh-CN": {},
    "en": _EN,
}
for _code, _values in _CORE_TABLES.items():
    TRANSLATIONS[_code] = {
        key: value for key, value in zip(CORE_KEYS, _values) if value
    }

_current_lang = "zh-CN"
_miss_log: set[str] = set()


def load_language() -> str:
    """从配置读取语言代码；非法或缺失时回退 zh-CN。"""
    global _current_lang
    code = "zh-CN"
    try:
        if LANG_CONFIG.exists():
            data = json.loads(LANG_CONFIG.read_text(encoding="utf-8"))
            candidate = str(data.get("language", ""))
            if candidate in LANG_CODES:
                code = candidate
    except (OSError, ValueError, TypeError):
        code = "zh-CN"
    _current_lang = code
    return code


def get_language() -> str:
    return _current_lang


def set_language(code: str, persist: bool = True) -> bool:
    """设置当前语言。返回是否接受该代码。"""
    global _current_lang
    if code not in LANG_CODES:
        return False
    _current_lang = code
    if persist:
        try:
            LANG_CONFIG.parent.mkdir(parents=True, exist_ok=True)
            LANG_CONFIG.write_text(
                json.dumps({"language": code}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass
    return True


def language_label(code: str) -> str:
    return _LANG_NAMES.get(code, code)


def t(text: str, lang: str | None = None) -> str:
    """翻译展示文案。

    回退顺序：目标语言 → 英文 → 源文案（zh-CN）。
    技术数据（模型名/路径/版本号）通常不在词库中，原样返回。
    """
    code = lang or _current_lang
    if code == "zh-CN" or not text:
        return text
    table = TRANSLATIONS.get(code, {})
    if text in table:
        return table[text]
    if code != "en" and text in _EN:
        return _EN[text]
    if code != "en" and re.search(r"[\u4e00-\u9fff]", text):
        # 动态文案（f-string 拼接）：按已知词条从长到短逐段替换。
        # 只替换长度 >= 3 的词条，避免把数据里的单字误伤。
        source_map = table if table else _EN
        pieces = sorted(
            ((key, value) for key, value in source_map.items() if len(key) >= 3),
            key=lambda kv: len(kv[0]), reverse=True,
        )
        partial = text
        for key, value in pieces:
            if key in partial:
                partial = partial.replace(key, value)
        if partial != text:
            return partial
        _miss_log.add(text)
    return text


def source_of(translated: str, lang: str | None = None) -> str:
    """把译文还原为源文案（用于 Combobox 等需要保留数据值的控件）。"""
    code = lang or _current_lang
    if code == "zh-CN":
        return translated
    table = TRANSLATIONS.get(code, {})
    for source, value in table.items():
        if value == translated:
            return source
    for source, value in _EN.items():
        if value == translated:
            return source
    return translated


def coverage(code: str) -> tuple[int, int]:
    """返回 (该语言词条数, 源语言词条总数)。"""
    total = len(_EN) + 1  # +1 for zh-CN 源文案本身
    if code == "zh-CN":
        return total, total
    return len(TRANSLATIONS.get(code, {})), total


def miss_count() -> int:
    return len(_miss_log)


class I18nStringVar(tk.StringVar):
    """展示用 StringVar：保存源值，get() 返回当前语言译文。

    data_only=True 时不翻译（用于 use_var 等参与业务逻辑的变量）。
    """

    def __init__(self, master: Any = None, value: str = "", name: str | None = None,
                 data_only: bool = False) -> None:
        self._i18n_source = value
        self._data_only = data_only
        super().__init__(master=master, value=value, name=name)

    def set(self, value: Any) -> None:
        source = "" if value is None else str(value)
        self._i18n_source = source
        shown = source if self._data_only else t(source)
        super().set(shown)

    def get(self) -> str:
        return super().get()

    def source(self) -> str:
        return self._i18n_source

    def refresh(self) -> None:
        """语言切换后按源值重算显示值。"""
        shown = self._i18n_source if self._data_only else t(self._i18n_source)
        super().set(shown)


# 模块导入时读取一次偏好；model_deck 在 __init__ 中再次调用以刷新控件。
load_language()
