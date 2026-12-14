(() => {
  "use strict";
  const shell = document.querySelector("#shell");
  if (!shell) return;
  const rail = shell.querySelector(".rail");
  if (!rail) return;

  // Add "HUD" navigation button to the left rail cleanly beside Haptics
  const button = document.createElement("button");
  button.type = "button";
  button.id = "hud-open";
  button.className = "rail-btn";
  button.title = "游戏 HUD / 手柄 UI";
  button.setAttribute("aria-label", "游戏 HUD");
  button.innerHTML =
    '<svg aria-hidden="true" width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round">' +
    '<rect x="2.5" y="4.5" width="19" height="15" rx="3"/>' +
    '<circle cx="8.5" cy="12" r="2.2"/><path d="M13 10.5h5M13 13.8h3.6"/></svg><span>HUD</span>';
  const anchorBtn = rail.querySelector("#feedback-open") || rail.querySelector('[data-rail="rumble"]');
  if (anchorBtn) anchorBtn.after(button);
  else rail.append(button);

  const panel = document.createElement("main");
  panel.id = "hud-panel";
  panel.hidden = true;
  shell.append(panel);

  const $ = q => panel.querySelector(q);
  const pages = ["全局设置", "实时预览", "布局编辑器", "开发者调试"];
  const SCENE_NAMES = {
    EXPLORATION: "自由探索",
    BUILDING: "建造模式",
    FARMING: "种植模式",
    FISHING: "钓鱼模式",
    INVENTORY: "背包界面",
    DIALOGUE: "对话界面",
    TOOL_SELECTION: "工具选择",
    MAP: "地图界面",
    SETTINGS: "设置界面",
  };
  const SCENE_KEYS = [
    ["exploration", "自由探索"],
    ["building", "建造模式"],
    ["farming", "种植模式"],
    ["fishing", "钓鱼模式"],
    ["inventory", "背包界面"],
    ["dialogue", "对话界面"],
    ["tool_selection", "工具选择"],
    ["map", "地图界面"],
    ["settings", "设置界面"],
  ];
  const ANCHORS = {
    bottom_right: "右下角",
    bottom_left: "左下角",
    top_right: "右上角",
    top_left: "左上角",
    bottom_center: "底部居中",
    right_center: "右侧居中",
    left_center: "左侧居中",
    custom: "自定义",
  };

  let hudState = null;
  let cfg = null;
  let previewData = null;
  let page = 0;
  let dirty = false;
  let pollTimer = null;
  let selectedItemId = "";
  let editorScene = "ALL";
  let undoStack = [];
  let redoStack = [];
  let previewOpts = {
    theme: "auto",
    variant: "",
    style: "color",
    scene: "EXPLORATION",
    bg: "meadow",
    demo_pressed: "",
    demo_combo: false,
    demo_hold: false,
    demo_hold_progress: 0.68,
    build_tool_group: 0,
  };

  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const clone = obj => JSON.parse(JSON.stringify(obj));

  async function apiGet(path) {
    const res = await fetch(path, { cache: "no-store" });
    const data = await res.json();
    if (!res.ok) throw new Error(data?.error || "读取 HUD 状态失败");
    return data;
  }

  async function apiPost(path, body = {}) {
    const data = await workbenchApi.post(path, body);
    if (!data || data.ok === false || data.error) {
      throw new Error(data?.error || "HUD 请求失败");
    }
    return data;
  }

  function note(msg, isError = false) {
    const el = $("#hud-message");
    if (!el) return;
    el.textContent = msg;
    el.classList.toggle("is-error", isError);
  }

  function pushUndo() {
    if (!cfg) return;
    undoStack.push(clone(cfg.hud.layout));
    if (undoStack.length > 40) undoStack.shift();
    redoStack = [];
  }

  function doUndo() {
    if (!undoStack.length || !cfg) return;
    redoStack.push(clone(cfg.hud.layout));
    cfg.hud.layout = undoStack.pop();
    dirty = true;
    refreshPreviewAndRender("已撤销布局修改");
  }

  function doRedo() {
    if (!redoStack.length || !cfg) return;
    undoStack.push(clone(cfg.hud.layout));
    cfg.hud.layout = redoStack.pop();
    dirty = true;
    refreshPreviewAndRender("已恢复布局修改");
  }

  function activeLayoutObj() {
    if (!cfg) return null;
    const base = cfg.hud.layout;
    if (editorScene === "ALL") return base;
    base.sceneLayouts = base.sceneLayouts || {};
    if (!base.sceneLayouts[editorScene]) {
      base.sceneLayouts[editorScene] = {
        anchor: base.anchor,
        offsetX: base.offsetX,
        offsetY: base.offsetY,
        spacing: base.spacing,
        maxItems: base.maxItems,
        orientation: base.orientation,
        hiddenActions: [],
        customPrompts: [],
        elementOverrides: {},
      };
    }
    return base.sceneLayouts[editorScene];
  }

  function glyphUrl(theme, variant, style, physical, pressed) {
    const q = new URLSearchParams({
      variant: variant || "",
      style: style || "color",
      state: pressed ? "pressed" : "normal",
      pack: cfg?.hud?.customPack || "",
    });
    return `/api/hud/glyph/${encodeURIComponent(theme)}/${encodeURIComponent(physical)}?${q.toString()}`;
  }

  function renderStageItems(data, { draggable = false } = {}) {
    if (!data || !Array.isArray(data.items)) return "";
    const w = Math.max(1, data.width || 1280);
    const h = Math.max(1, data.height || 720);
    const styleCls = "style-" + esc(data.style || "color");
    return data.items.map(it => {
      const hPct = Math.max(5.4, (it.height / h) * 100);
      const cxPct = ((it.px_x + it.width * 0.5) / w) * 100;
      const topPct = Math.max(1.5, Math.min(97.5 - hPct, (it.px_y / h) * 100));
      let posStyle;
      if (!draggable && cxPct >= 55) {
        const rightPct = Math.max(1.5, Math.min(82, ((w - (it.px_x + it.width)) / w) * 100));
        posStyle = `right:${rightPct.toFixed(2)}%;top:${topPct.toFixed(2)}%;min-width:17%;`;
      } else {
        const leftPct = Math.max(1.2, Math.min(76, (it.px_x / w) * 100));
        posStyle = `left:${leftPct.toFixed(2)}%;top:${topPct.toFixed(2)}%;min-width:17%;`;
      }
      const selected = draggable && selectedItemId === it.id;
      const iconPx = Math.max(16, Math.min(26, Math.round((cfg?.hud?.iconSize || 32) * 0.60 * (data.scale || 1))));
      const btnsHtml = (it.buttons || []).map((b, idx) => {
        const ring = (it.hold_progress > 0.02 && idx === (it.buttons.length - 1))
          ? `<svg class="hud-hold-ring" viewBox="0 0 36 36"><circle cx="18" cy="18" r="15.5" fill="none" stroke="rgba(255,255,255,.28)" stroke-width="2.5"/><circle cx="18" cy="18" r="15.5" fill="none" stroke="#2B82FF" stroke-width="3" stroke-dasharray="${(it.hold_progress * 97.4).toFixed(1)} 97.4" stroke-linecap="round" transform="rotate(-90 18 18)"/></svg>`
          : "";
        const plus = idx > 0 ? '<span class="hud-combo-plus">+</span>' : "";
        const src = glyphUrl(data.theme, data.variant, data.style, b.physical, it.pressed);
        return `${plus}<span class="hud-glyph-wrap">${ring}<img class="hud-glyph-img" src="${src}" alt="${esc(b.label)}" height="${iconPx}" style="height:${iconPx}px;width:auto"></span>`;
      }).join("");
      return `<div class="hud-stage-item ${styleCls} ${draggable ? "draggable" : ""} ${selected ? "selected" : ""} ${it.pressed ? "pressed" : ""}" ` +
        `data-item-id="${esc(it.id)}" style="${posStyle}min-height:${hPct.toFixed(2)}%;opacity:${((it.opacity ?? 1) * (data.opacity ?? 0.92)).toFixed(2)}">` +
        `${btnsHtml}<span class="hud-item-text">${esc(it.label)}</span></div>`;
    }).join("");
  }

  function renderSettingsPage() {
    const h = cfg.hud;
    const lay = h.layout;
    const rec = h.recognition;
    const packs = hudState?.custom_packs || [];
    return `<div class="hud-grid">
      <div class="hud-col">
        <section>
          <h2>全局显示与主题</h2>
          <label class="hud-field"><span>启用游戏内 HUD</span><input type="checkbox" data-hbind="enabled" ${h.enabled ? "checked" : ""}></label>
          <label class="hud-field"><span>手柄图标主题</span>
            <select data-hbind="theme">
              <option value="auto" ${h.theme === "auto" ? "selected" : ""}>自动识别当前手柄</option>
              <option value="playstation" ${h.theme === "playstation" ? "selected" : ""}>PlayStation (DualSense / DualShock)</option>
              <option value="xbox" ${h.theme === "xbox" ? "selected" : ""}>Xbox (One / Series / 兼容)</option>
              <option value="switch" ${h.theme === "switch" ? "selected" : ""}>Nintendo Switch (B/A/Y/X)</option>
            </select>
          </label>
          <label class="hud-field"><span>图标配色风格</span>
            <select data-hbind="style">
              <option value="color" ${h.style === "color" ? "selected" : ""}>彩色经典</option>
              <option value="mono" ${h.style === "mono" ? "selected" : ""}>黑白极简</option>
              <option value="light" ${h.style === "light" ? "selected" : ""}>浅色瓷白（暗背景）</option>
              <option value="dark" ${h.style === "dark" ? "selected" : ""}>深色磨砂（亮背景）</option>
            </select>
          </label>
          <label class="hud-field"><span>HUD 显示模式</span>
            <select data-hbind="mode">
              <option value="hybrid" ${h.mode === "hybrid" ? "selected" : ""}>混合模式（固定 + 动态情境 + 原位覆盖）</option>
              <option value="context" ${h.mode === "context" ? "selected" : ""}>动态情境模式（Mode C）</option>
              <option value="fixed" ${h.mode === "fixed" ? "selected" : ""}>固定布局模式（Mode A）</option>
              <option value="cover" ${h.mode === "cover" ? "selected" : ""}>原位视觉覆盖模式（Mode B）</option>
            </select>
          </label>
          <label class="hud-field"><span>自定义图标包</span>
            <select data-hbind="customPack">
              <option value="" ${!h.customPack ? "selected" : ""}>内置原创矢量包（${hudState?.glyph_manifest?.total_assets || 208} 个）</option>
              ${packs.map(p => `<option value="${esc(p)}" ${h.customPack === p ? "selected" : ""}>${esc(p)}</option>`).join("")}
            </select>
          </label>
          <label class="hud-field"><span>透明度</span>
            <span class="hud-field-ctrl"><input type="range" min="0.2" max="1" step="0.02" value="${h.opacity}" data-hbind="opacity"><output>${Math.round(h.opacity * 100)}%</output></span>
          </label>
          <label class="hud-field"><span>整体缩放</span>
            <span class="hud-field-ctrl"><input type="range" min="0.6" max="2" step="0.05" value="${h.scale}" data-hbind="scale"><output>${Math.round(h.scale * 100)}%</output></span>
          </label>
          <label class="hud-field"><span>图标基准尺寸 (px)</span>
            <span class="hud-field-ctrl"><input type="range" min="20" max="56" step="2" value="${h.iconSize}" data-hbind="iconSize"><output>${h.iconSize}px</output></span>
          </label>
        </section>

        <section>
          <h2>动态交互与自动隐藏</h2>
          <label class="hud-field"><span>轻量动画效果（淡入/按下高亮/长按环）</span><input type="checkbox" data-hbind="animation" ${h.animation ? "checked" : ""}></label>
          <label class="hud-field"><span>显示当前游戏场景徽章</span><input type="checkbox" data-hbind="showSceneBadge" ${h.showSceneBadge ? "checked" : ""}></label>
          <label class="hud-field"><span>键鼠输入时自动隐藏手柄 HUD</span><input type="checkbox" data-hbind="hideOnKeyboardMouse" ${h.hideOnKeyboardMouse ? "checked" : ""}></label>
          <label class="hud-field"><span>输入模式判定策略</span>
            <select data-hbind="inputModePolicy">
              <option value="auto" ${h.inputModePolicy === "auto" ? "selected" : ""}>自动切换（硬件 Raw Input 过滤模拟键鼠）</option>
              <option value="controller" ${h.inputModePolicy === "controller" ? "selected" : ""}>手动锁定手柄模式</option>
              <option value="kbm" ${h.inputModePolicy === "kbm" ? "selected" : ""}>手动锁定键鼠模式（隐藏 HUD）</option>
            </select>
          </label>
          <label class="hud-field"><span>游戏窗口失焦时隐藏</span><input type="checkbox" data-hbind="hideWhenInactive" ${h.hideWhenInactive ? "checked" : ""}></label>
          <label class="hud-field"><span>无操作自动淡出 (秒，0 关闭)</span>
            <input type="number" min="0" max="60" step="1" value="${h.autoHideSeconds}" data-hbind="autoHideSeconds">
          </label>
        </section>
      </div>

      <div class="hud-col">
        <section>
          <h2>固定锚点与排版</h2>
          <label class="hud-field"><span>显示位置锚点</span>
            <select data-hbind="layout.anchor">
              ${Object.entries(ANCHORS).map(([k, v]) => `<option value="${k}" ${lay.anchor === k ? "selected" : ""}>${v}</option>`).join("")}
            </select>
          </label>
          <label class="hud-field"><span>排列方向</span>
            <select data-hbind="layout.orientation">
              <option value="vertical" ${lay.orientation === "vertical" ? "selected" : ""}>纵向列表</option>
              <option value="horizontal" ${lay.orientation === "horizontal" ? "selected" : ""}>横向底栏</option>
            </select>
          </label>
          <label class="hud-field"><span>水平偏移 X / 垂直偏移 Y (px)</span>
            <span class="hud-field-ctrl">
              <input type="number" min="-1000" max="1000" value="${lay.offsetX}" data-hbind="layout.offsetX">
              <input type="number" min="-1000" max="1000" value="${lay.offsetY}" data-hbind="layout.offsetY">
            </span>
          </label>
          <label class="hud-field"><span>元素间距 (px) / 最大条数</span>
            <span class="hud-field-ctrl">
              <input type="number" min="2" max="36" value="${lay.spacing}" data-hbind="layout.spacing">
              <input type="number" min="1" max="16" value="${lay.maxItems}" data-hbind="layout.maxItems">
            </span>
          </label>
        </section>

        <section>
          <h2>本地键盘提示识别（原位覆盖 Mode B）</h2>
          <label class="hud-field"><span>启用本地模板识别（零上传、仅目标游戏窗口）</span><input type="checkbox" data-hbind="recognition.enabled" ${rec.enabled ? "checked" : ""}></label>
          <label class="hud-field"><span>匹配置信度阈值</span>
            <span class="hud-field-ctrl"><input type="range" min="0.5" max="0.99" step="0.01" value="${rec.confidenceThreshold}" data-hbind="recognition.confidenceThreshold"><output>${Math.round(rec.confidenceThreshold * 100)}%</output></span>
          </label>
          <label class="hud-field"><span>识别采样帧率 (1–30 FPS)</span>
            <input type="number" min="1" max="30" value="${rec.captureFps}" data-hbind="recognition.captureFps">
          </label>
          <label class="hud-field"><span>原位视觉遮罩策略</span>
            <select data-hbind="recognition.coverStrategy">
              <option value="auto" ${rec.coverStrategy === "auto" ? "selected" : ""}>自动按背景方差选择</option>
              <option value="opaque" ${rec.coverStrategy === "opaque" ? "selected" : ""}>不透明匹配底色遮罩</option>
              <option value="translucent" ${rec.coverStrategy === "translucent" ? "selected" : ""}>半透明紧凑遮罩</option>
              <option value="adjacent" ${rec.coverStrategy === "adjacent" ? "selected" : ""}>动态背景相邻独立徽章</option>
            </select>
          </label>
          <div class="hud-row" style="margin-top:10px">
            <button type="button" data-hop="reload-templates">重载本地 UI 模板（当前 ${hudState?.recognition?.template_count ?? 0} 个）</button>
          </div>
        </section>

        <section>
          <h2>情境场景开关</h2>
          <div class="hud-scene-grid">
            ${SCENE_KEYS.map(([k, lbl]) => {
              const on = h.scenes?.[k]?.enabled !== false;
              return `<label class="hud-scene-item"><span>${lbl}</span><input type="checkbox" data-hbind="scenes.${k}.enabled" ${on ? "checked" : ""}></label>`;
            }).join("")}
          </div>
          <div class="hud-row" style="margin-top:14px">
            <button type="button" data-hop="reset">恢复 HUD 默认设置</button>
          </div>
        </section>
      </div>
    </div>`;
  }

  function renderPreviewPage() {
    const p = previewData;
    const bgCls = "bg-" + esc(previewOpts.bg);
    return `<div class="hud-grid wide">
      <section>
        <div class="hud-stage-banner">
          <span>实时预览模式 · 使用你当前的真实改键配置（与真实游戏运行态严格隔离）</span>
          <span>${esc(p?.theme?.toUpperCase() || "AUTO")} · ${esc(p?.scene_title || "自由探索")}</span>
        </div>
        <div class="hud-stage ${bgCls}" id="hud-preview-stage">
          ${cfg.hud.showSceneBadge ? `<div class="hud-stage-scene">${esc(p?.scene_title || "自由探索")}</div>` : ""}
          ${renderStageItems(p, { draggable: false })}
        </div>
      </section>

      <div class="hud-col">
        <section>
          <h2>预览控制台</h2>
          <label class="hud-field"><span>模拟手柄主题</span>
            <select data-preview="theme-variant">
              <option value="auto:" ${previewOpts.theme === "auto" ? "selected" : ""}>跟随自动识别</option>
              <option value="playstation:dualsense" ${previewOpts.theme === "playstation" && previewOpts.variant !== "dualshock" ? "selected" : ""}>PlayStation · DualSense</option>
              <option value="playstation:dualshock" ${previewOpts.theme === "playstation" && previewOpts.variant === "dualshock" ? "selected" : ""}>PlayStation · DualShock 4</option>
              <option value="xbox:default" ${previewOpts.theme === "xbox" ? "selected" : ""}>Xbox One / Series</option>
              <option value="switch:pro_controller" ${previewOpts.theme === "switch" && previewOpts.variant !== "joycon" ? "selected" : ""}>Switch · Pro Controller</option>
              <option value="switch:joycon" ${previewOpts.theme === "switch" && previewOpts.variant === "joycon" ? "selected" : ""}>Switch · Joy-Con</option>
            </select>
          </label>
          <label class="hud-field"><span>模拟游戏场景</span>
            <select data-preview="scene">
              ${Object.entries(SCENE_NAMES).map(([k, v]) => `<option value="${k}" ${previewOpts.scene === k ? "selected" : ""}>${v}</option>`).join("")}
            </select>
          </label>
          ${previewOpts.scene === "BUILDING" ? `
          <label class="hud-field"><span>建造工具组</span>
            <select data-preview="build_tool_group">
              <option value="0" ${previewOpts.build_tool_group === 0 ? "selected" : ""}>道路 / 印花</option>
              <option value="1" ${previewOpts.build_tool_group === 1 ? "selected" : ""}>河流</option>
              <option value="2" ${previewOpts.build_tool_group === 2 ? "selected" : ""}>山体</option>
            </select>
          </label>` : ""}
          <label class="hud-field"><span>预览背景明暗</span>
            <select data-preview="bg">
              <option value="meadow" ${previewOpts.bg === "meadow" ? "selected" : ""}>星布谷地草地昼景</option>
              <option value="day" ${previewOpts.bg === "day" ? "selected" : ""}>高亮度晴空</option>
              <option value="night" ${previewOpts.bg === "night" ? "selected" : ""}>夜晚深色背景</option>
            </select>
          </label>
          <label class="hud-field"><span>预览图标风格</span>
            <select data-preview="style">
              <option value="color" ${previewOpts.style === "color" ? "selected" : ""}>彩色</option>
              <option value="mono" ${previewOpts.style === "mono" ? "selected" : ""}>黑白</option>
              <option value="light" ${previewOpts.style === "light" ? "selected" : ""}>浅色瓷白</option>
              <option value="dark" ${previewOpts.style === "dark" ? "selected" : ""}>深色磨砂</option>
            </select>
          </label>
          <label class="hud-field"><span>模拟按下高亮</span>
            <select data-preview="demo_pressed">
              <option value="" ${!previewOpts.demo_pressed ? "selected" : ""}>无</option>
              <option value="FACE_SOUTH" ${previewOpts.demo_pressed === "FACE_SOUTH" ? "selected" : ""}>南面键 (× / A / B)</option>
              <option value="FACE_EAST" ${previewOpts.demo_pressed === "FACE_EAST" ? "selected" : ""}>东面键 (○ / B / A)</option>
              <option value="RIGHT_TRIGGER" ${previewOpts.demo_pressed === "RIGHT_TRIGGER" ? "selected" : ""}>右扳机 (R2 / RT / ZR)</option>
              <option value="LEFT_TRIGGER" ${previewOpts.demo_pressed === "LEFT_TRIGGER" ? "selected" : ""}>左扳机 (L2 / LT / ZL)</option>
            </select>
          </label>
          <label class="hud-field"><span>组合键修饰演示 (LB / L1)</span><input type="checkbox" data-preview="demo_combo" ${previewOpts.demo_combo ? "checked" : ""}></label>
          <label class="hud-field"><span>长按进度环演示</span><input type="checkbox" data-preview="demo_hold" ${previewOpts.demo_hold ? "checked" : ""}></label>
          ${previewOpts.demo_hold ? `
          <label class="hud-field"><span>长按进度</span>
            <span class="hud-field-ctrl"><input type="range" min="0.05" max="1" step="0.05" value="${previewOpts.demo_hold_progress}" data-preview="demo_hold_progress"><output>${Math.round(previewOpts.demo_hold_progress * 100)}%</output></span>
          </label>` : ""}
        </section>
      </div>
    </div>`;
  }

  function renderEditorPage() {
    const lay = activeLayoutObj();
    const p = previewData;
    const selItem = (p?.items || []).find(i => i.id === selectedItemId) || (p?.items || [])[0];
    if (selItem && !selectedItemId) selectedItemId = selItem.id;
    const ov = selItem ? (lay.elementOverrides?.[selItem.id] || {}) : {};
    const hiddenSet = new Set(lay.hiddenActions || []);

    return `<div class="hud-grid wide">
      <section>
        <div class="hud-stage-banner">
          <span>可视化布局编辑器（归一化 0–1 坐标，自动适配任意分辨率与 DPI）</span>
          <div class="hud-row">
            <button type="button" data-hop="undo" ${undoStack.length ? "" : "disabled"}>撤销</button>
            <button type="button" data-hop="redo" ${redoStack.length ? "" : "disabled"}>恢复</button>
            <button type="button" data-hop="export-layout">导出布局</button>
            <button type="button" data-hop="import-layout-btn">导入布局</button>
            <input type="file" id="hud-import-file" accept=".json,application/json" hidden>
          </div>
        </div>
        <div class="hud-stage bg-meadow" id="hud-editor-stage">
          <div class="hud-stage-grid"></div>
          <div class="hud-stage-scene">${editorScene === "ALL" ? "全局布局" : esc(SCENE_NAMES[editorScene.toUpperCase()] || editorScene)}</div>
          ${renderStageItems(p, { draggable: true })}
        </div>
        <div class="hud-row" style="margin-top:12px">
          <button type="button" data-align="left">左对齐</button>
          <button type="button" data-align="center">水平居中</button>
          <button type="button" data-align="right">右对齐</button>
          <button type="button" data-align="top">顶部对齐</button>
          <button type="button" data-align="bottom">底部对齐</button>
          <button type="button" data-hop="clear-overrides">重置自由定位</button>
        </div>
      </section>

      <div class="hud-col">
        <section>
          <h2>编辑范围与元素属性</h2>
          <label class="hud-field"><span>编辑场景布局</span>
            <select id="hud-editor-scene">
              <option value="ALL" ${editorScene === "ALL" ? "selected" : ""}>全局默认布局</option>
              ${SCENE_KEYS.map(([k, lbl]) => `<option value="${k}" ${editorScene === k ? "selected" : ""}>独立场景 · ${lbl}</option>`).join("")}
            </select>
          </label>
          <label class="hud-field"><span>窗口锚点</span>
            <select data-edlay="anchor">
              ${Object.entries(ANCHORS).map(([k, v]) => `<option value="${k}" ${lay.anchor === k ? "selected" : ""}>${v}</option>`).join("")}
            </select>
          </label>
          <label class="hud-field"><span>元素间距 (px)</span>
            <input type="number" min="2" max="36" value="${lay.spacing}" data-edlay="spacing">
          </label>
          ${selItem ? `
          <h3>选中元素 · ${esc(selItem.label)}</h3>
          <label class="hud-field"><span>归一化 X / Y</span>
            <span class="hud-field-ctrl">
              <input type="number" min="0.02" max="0.98" step="0.01" value="${(ov.normX ?? selItem.norm_x ?? 0.85).toFixed(2)}" data-edov="normX">
              <input type="number" min="0.02" max="0.98" step="0.01" value="${(ov.normY ?? selItem.norm_y ?? 0.80).toFixed(2)}" data-edov="normY">
            </span>
          </label>
          <label class="hud-field"><span>单元素缩放</span>
            <span class="hud-field-ctrl"><input type="range" min="0.5" max="2" step="0.05" value="${ov.scale ?? 1}" data-edov="scale"><output>${Math.round((ov.scale ?? 1) * 100)}%</output></span>
          </label>
          <label class="hud-field"><span>单元素透明度</span>
            <span class="hud-field-ctrl"><input type="range" min="0.1" max="1" step="0.05" value="${ov.opacity ?? 1}" data-edov="opacity"><output>${Math.round((ov.opacity ?? 1) * 100)}%</output></span>
          </label>
          <div class="hud-row" style="margin-top:8px">
            <button type="button" data-hop="toggle-hide-item">${hiddenSet.has(selItem.id) ? "恢复显示此提示" : "隐藏此提示"}</button>
            ${selItem.custom ? '<button type="button" class="warn-btn" data-hop="delete-custom">删除自定义提示</button>' : ""}
          </div>` : "<p>当前场景无可见元素。</p>"}
        </section>

        <section>
          <h2>添加自定义提示</h2>
          <label class="hud-field"><span>提示文字</span><input type="text" id="hud-custom-label" placeholder="例如：快速拍照" maxlength="32"></label>
          <label class="hud-field"><span>物理按键</span>
            <select id="hud-custom-btn">
              <option value="FACE_SOUTH">FACE_SOUTH (× / A / B)</option>
              <option value="FACE_EAST">FACE_EAST (○ / B / A)</option>
              <option value="FACE_WEST">FACE_WEST (□ / X / Y)</option>
              <option value="FACE_NORTH">FACE_NORTH (△ / Y / X)</option>
              <option value="LEFT_BUMPER">LEFT_BUMPER (L1 / LB / L)</option>
              <option value="RIGHT_BUMPER">RIGHT_BUMPER (R1 / RB / R)</option>
              <option value="LEFT_TRIGGER">LEFT_TRIGGER (L2 / LT / ZL)</option>
              <option value="RIGHT_TRIGGER">RIGHT_TRIGGER (R2 / RT / ZR)</option>
              <option value="MENU">MENU (Options / Menu / +)</option>
              <option value="VIEW">VIEW (Create / View / −)</option>
            </select>
          </label>
          <div class="hud-row" style="margin-top:8px">
            <button type="button" class="primary" data-hop="add-custom">添加到当前布局</button>
          </div>
          ${hiddenSet.size ? `<div style="margin-top:10px;font-size:12px;color:var(--ink-2)">已隐藏提示：${[...hiddenSet].map(id => `<button type="button" data-unhide="${esc(id)}" style="min-height:26px;padding:0 8px;margin:2px">${esc(id)} ×</button>`).join("")}</div>` : ""}
        </section>
      </div>
    </div>`;
  }

  function renderDebugPage() {
    const s = hudState || {};
    const w = s.window || {};
    const c = s.controller || {};
    const ac = c.active_controller || {};
    const ctx = s.context || {};
    const im = s.input_mode || {};
    const ov = s.overlay || {};
    const cap = s.capture || {};
    const rec = s.recognition || {};
    const items = s.active_items || [];
    const tracks = rec.tracked_targets || [];
    const errors = s.errors || [];

    return `<div class="hud-grid">
      <div class="hud-col">
        <section>
          <h2>游戏窗口与进程追踪</h2>
          <dl class="hud-kv">
            <dt>游戏进程 PID</dt><dd>${w.pid || "未检测到 PetitPlanet.exe"}</dd>
            <dt>窗口句柄 HWND</dt><dd>${w.hwnd ? "0x" + Number(w.hwnd).toString(16).toUpperCase() : "—"}</dd>
            <dt>窗口标题</dt><dd>${esc(w.title || "—")}</dd>
            <dt>客户区尺寸</dt><dd>${w.width || 0} × ${w.height || 0} px（${w.left || 0}, ${w.top || 0}）</dd>
            <dt>DPI 与缩放</dt><dd>${w.dpi || 96} DPI (${Math.round((w.scale || 1) * 100)}%)</dd>
            <dt>窗口状态</dt><dd>${w.running ? (w.minimized ? "已最小化" : (w.foreground ? "前台运行中" : "后台运行")) : "未运行"}</dd>
            <dt>所在显示器</dt><dd>${Array.isArray(w.monitor) ? w.monitor.join(", ") : "—"}</dd>
          </dl>
        </section>

        <section>
          <h2>手柄识别与输入模式</h2>
          <dl class="hud-kv">
            <dt>当前手柄型号</dt><dd>${esc(ac.display_name || "未连接")} (${esc(ac.model || "none")})</dd>
            <dt>识别置信度</dt><dd>${esc(ac.confidence || "—")} ${ac.is_virtual_suspected ? "· ⚠ 疑似虚拟手柄" : ""}</dd>
            <dt>虚拟手柄提示</dt><dd>${esc(ac.virtual_reason || "无")}</dd>
            <dt>生效图标主题</dt><dd>${esc(c.active_theme || "xbox")} / ${esc(c.active_variant || "default")}（偏好：${esc(c.theme_preference || "auto")}）</dd>
            <dt>单只 Joy-Con 横握</dt><dd>${ac.single_joycon_horizontal ? "是" : "否"}</dd>
            <dt>硬件能力</dt><dd>${esc((ac.capabilities || []).join(", ") || "无")}</dd>
            <dt>输入模式</dt><dd>${esc(im.mode || "controller")}（策略：${esc(im.policy || "auto")} · RawInput=${im.raw_input_active ? "运行中" : "降级"}）</dd>
            <dt>模拟键鼠过滤统计</dt><dd>已忽略合成事件 ${im.synthetic_ignored ?? 0} 次 · 真实键鼠 ${im.real_kbm_events ?? 0} 次</dd>
          </dl>
        </section>

        <section>
          <h2>场景状态机与触觉联动</h2>
          <dl class="hud-kv">
            <dt>当前游戏场景</dt><dd>${esc(ctx.label || ctx.scene || "UNKNOWN")} (${esc(ctx.scene || "UNKNOWN")})</dd>
            <dt>场景置信度</dt><dd>${Math.round((ctx.confidence || 0) * 100)}% · 来源：${esc((ctx.source || []).join(", "))}</dd>
            <dt>最近触觉/音频事件</dt><dd>${esc(ctx.substate?.recent_audio_event || "无")}</dd>
            <dt>模式冲突记录</dt><dd>${(ctx.conflicts || []).length} 条</dd>
          </dl>
          <label class="hud-field" style="margin-top:8px"><span>调试手动钉住场景</span>
            <select id="hud-debug-scene">
              <option value="">自动推导（默认）</option>
              ${Object.entries(SCENE_NAMES).map(([k, v]) => `<option value="${k}" ${ctx.substate?.manual_override === k ? "selected" : ""}>${v} (${k})</option>`).join("")}
            </select>
          </label>
        </section>
      </div>

      <div class="hud-col">
        <section>
          <h2>渲染与采集实测性能</h2>
          <dl class="hud-kv">
            <dt>覆盖层渲染后端</dt><dd>${esc(ov.backend || "Unavailable")}</dd>
            <dt>HUD 渲染帧率</dt><dd>${ov.fps ?? 0} FPS · 单帧耗时 ${ov.avg_frame_ms ?? 0} ms（累计 ${ov.rendered_frames ?? 0} 帧）</dd>
            <dt>截屏排除保护</dt><dd>${ov.wda_excluded ? "已启用 WDA_EXCLUDEFROMCAPTURE" : "未激活"}</dd>
            <dt>窗口画面捕获</dt><dd>${esc(cap.backend || "—")} · ${cap.fps ?? 0} FPS · ${cap.last_ms ?? 0} ms（尺寸 ${(cap.frame_size || [0, 0]).join("×")}）</dd>
            <dt>模板识别引擎</dt><dd>${esc(rec.backend || "—")} · ${rec.last_process_ms ?? 0} ms · 模板数 ${rec.template_count ?? 0}</dd>
            <dt>进程工作集内存</dt><dd>${s.resources?.memory_mb != null ? s.resources.memory_mb + " MB" : "—"}</dd>
          </dl>
        </section>

        <section>
          <h2>当前绑定解析与已识别键盘图标</h2>
          <div class="hud-table-wrap">
            <table>
              <thead><tr><th>动作</th><th>原键鼠</th><th>当前手柄图标</th><th>模式</th></tr></thead>
              <tbody>
                ${items.length ? items.map(it => `<tr><td>${esc(it.label)}</td><td>${esc(it.key_label || "—")}</td><td>${esc((it.buttons || []).map(b => b.label).join(" + "))}</td><td>${esc(it.mode)}</td></tr>`).join("") : '<tr><td colspan="4">当前无活动提示项</td></tr>'}
              </tbody>
            </table>
          </div>
          <h3>已跟踪键盘识别目标 (${tracks.length})</h3>
          <div class="hud-table-wrap">
            <table>
              <thead><tr><th>按键</th><th>坐标 (x,y,w,h)</th><th>置信度</th><th>策略 / 帧数</th></tr></thead>
              <tbody>
                ${tracks.length ? tracks.map(t => `<tr><td>${esc(t.key_token)}</td><td>${t.x},${t.y},${t.width},${t.height}</td><td>${Math.round(t.confidence * 100)}%</td><td>${esc(t.strategy)} · ${t.seen_frames}f</td></tr>`).join("") : '<tr><td colspan="4">暂无识别目标（请在工具中采集真实游戏模板后启用 Mode B）</td></tr>'}
              </tbody>
            </table>
          </div>
        </section>

        <section>
          <h2>捕获与渲染错误日志</h2>
          <div class="hud-log">${errors.length ? errors.map(e => `[${esc(e.stage)}] ${esc(e.error)}`).join("<br>") : "无错误记录（隔离机制正常）"}</div>
        </section>
      </div>
    </div>`;
  }

  function renderChips() {
    const s = hudState || {};
    const c = s.controller || {};
    const ov = s.overlay || {};
    const w = s.window || {};
    const ctx = s.context || {};
    const chips = [
      `<span class="hud-chip ${cfg?.hud?.enabled ? "ok" : ""}">${cfg?.hud?.enabled ? "HUD 已启用" : "HUD 已关闭"}</span>`,
      `<span class="hud-chip blue">主题：${esc((c.active_theme || "xbox").toUpperCase())}</span>`,
      `<span class="hud-chip ${w.running ? "ok" : ""}">${w.running ? `星布谷地 ${w.width}×${w.height} · ${Math.round((w.scale || 1) * 100)}%` : "等待《星布谷地》运行"}</span>`,
      `<span class="hud-chip">场景：${esc(ctx.label || "待机")}</span>`,
      `<span class="hud-chip">${ov.active ? `${ov.fps ?? 0} FPS · ${esc(ov.hardware_accel ? "GPU 合成" : "WARP")}` : "原生覆盖层待机"}</span>`,
    ];
    if (c.active_controller?.is_virtual_suspected) {
      chips.push('<span class="hud-chip warn">⚠ 检测到虚拟手柄，必要时请手动指定图标主题</span>');
    }
    return chips.join("");
  }

  function render() {
    if (!cfg) {
      panel.innerHTML = '<div class="hud-wrap"><header><h1>游戏 HUD</h1><p id="hud-message">正在加载 HUD 服务...</p></header></div>';
      return;
    }
    const navBtns = pages.map((title, i) => `<button type="button" data-hpage="${i}" aria-pressed="${page === i}">${title}</button>`).join("");
    let body = "";
    if (page === 0) body = renderSettingsPage();
    else if (page === 1) body = renderPreviewPage();
    else if (page === 2) body = renderEditorPage();
    else body = renderDebugPage();

    const editing = !!hudState?.edit_mode;
    panel.innerHTML = `<div class="hud-wrap">
      <header>
        <div class="hud-top">
          <div class="hud-title-group"><h1>游戏 HUD · 多手柄动态提示</h1></div>
          <div class="hud-actions">
            <button type="button" class="primary" data-hop="save">${dirty ? "保存更改 *" : "已保存"}</button>
            <button type="button" class="${editing ? "warn-btn" : ""}" data-hop="toggle-overlay-edit">${editing ? "退出覆盖层编辑 (ESC)" : "游戏内拖动编辑"}</button>
            <button type="button" data-hop="close">返回工作台</button>
          </div>
        </div>
        <div class="hud-chips" id="hud-chips">${renderChips()}</div>
        <nav class="hud-nav-bar" aria-label="HUD 工作台分页">
          <span class="hud-nav-slider" style="transform:translateX(${page * 100}%)"></span>
          ${navBtns}
        </nav>
      </header>
      <p id="hud-message" role="status"></p>
      ${body}
    </div>`;
    bindEditorDrag();
  }

  async function refreshPreview() {
    if (!cfg) return;
    const isEditor = page === 2;
    const reqScene = isEditor
      ? (editorScene === "ALL" ? "EXPLORATION" : editorScene.toUpperCase())
      : previewOpts.scene;
    const lay = isEditor ? activeLayoutObj() : cfg.hud.layout;
    const res = await apiPost("/api/hud/preview", {
      theme: isEditor ? cfg.hud.theme : previewOpts.theme,
      variant: isEditor ? "" : previewOpts.variant,
      style: isEditor ? cfg.hud.style : previewOpts.style,
      scene: reqScene,
      mode: cfg.hud.mode === "cover" ? "hybrid" : cfg.hud.mode,
      opacity: cfg.hud.opacity,
      scale: cfg.hud.scale,
      iconSize: cfg.hud.iconSize,
      layout: lay,
      demo_pressed: isEditor ? "" : previewOpts.demo_pressed,
      demo_combo: isEditor ? false : previewOpts.demo_combo,
      demo_hold: isEditor ? false : previewOpts.demo_hold,
      demo_hold_progress: previewOpts.demo_hold_progress,
      build_tool_group: previewOpts.build_tool_group,
      width: 1280,
      height: 720,
    });
    previewData = res.preview;
  }

  async function refreshPreviewAndRender(msg) {
    try {
      if (page === 1 || page === 2) await refreshPreview();
      render();
      if (msg) note(msg);
    } catch (e) {
      note(e.message, true);
    }
  }

  function bindEditorDrag() {
    const stage = $("#hud-editor-stage");
    if (!stage || !cfg) return;
    let dragging = null;
    stage.addEventListener("pointerdown", ev => {
      const card = ev.target.closest(".hud-stage-item");
      if (!card) return;
      const id = card.dataset.itemId;
      selectedItemId = id;
      const rect = stage.getBoundingClientRect();
      const cardRect = card.getBoundingClientRect();
      dragging = {
        id,
        card,
        stageRect: rect,
        offsetX: ev.clientX - cardRect.left,
        offsetY: ev.clientY - cardRect.top,
        cardW: cardRect.width,
        cardH: cardRect.height,
        moved: false,
      };
      card.setPointerCapture(ev.pointerId);
      stage.querySelectorAll(".hud-stage-item.selected").forEach(n => n.classList.remove("selected"));
      card.classList.add("selected");
    });

    stage.addEventListener("pointermove", ev => {
      if (!dragging) return;
      dragging.moved = true;
      const { stageRect, offsetX, offsetY, cardW, cardH, card } = dragging;
      const px = Math.max(4, Math.min(stageRect.width - cardW - 4, ev.clientX - stageRect.left - offsetX));
      const py = Math.max(4, Math.min(stageRect.height - cardH - 4, ev.clientY - stageRect.top - offsetY));
      card.style.left = ((px / stageRect.width) * 100).toFixed(2) + "%";
      card.style.top = ((py / stageRect.height) * 100).toFixed(2) + "%";
      dragging.lastNormX = Math.max(0.02, Math.min(0.98, (px + cardW * 0.5) / stageRect.width));
      dragging.lastNormY = Math.max(0.02, Math.min(0.98, (py + cardH * 0.5) / stageRect.height));
    });

    stage.addEventListener("pointerup", () => {
      if (!dragging) return;
      const d = dragging;
      dragging = null;
      if (d.moved && d.lastNormX != null) {
        pushUndo();
        const lay = activeLayoutObj();
        lay.elementOverrides = lay.elementOverrides || {};
        lay.elementOverrides[d.id] = {
          ...(lay.elementOverrides[d.id] || {}),
          normX: Number(d.lastNormX.toFixed(4)),
          normY: Number(d.lastNormY.toFixed(4)),
        };
        dirty = true;
        refreshPreviewAndRender("已更新元素位置（点击保存即可持久化）");
      } else {
        render();
      }
    });
  }

  async function fetchState(full = false) {
    const data = await apiGet(full ? "/api/hud" : "/api/hud/state");
    hudState = full ? data : { ...hudState, ...data };
    if (full && data.config) {
      cfg = clone(data.config);
      dirty = false;
    }
    const chipsEl = $("#hud-chips");
    if (chipsEl) chipsEl.innerHTML = renderChips();
    if (page === 3 && !panel.hidden) {
      const y = panel.scrollTop;
      render();
      panel.scrollTop = y;
    }
  }

  function startPoll() {
    clearTimeout(pollTimer);
    if (panel.hidden) return;
    pollTimer = setTimeout(async () => {
      try {
        await fetchState(false);
      } catch (_e) { /* keep polling */ }
      startPoll();
    }, page === 3 ? 450 : 1200);
  }

  function closePanel(focusBtn = false) {
    clearTimeout(pollTimer);
    panel.hidden = true;
    shell.classList.remove("hud-open");
    button.classList.remove("active");
    if (focusBtn) button.focus({ preventScroll: true });
  }

  button.onclick = async () => {
    if (!panel.hidden) {
      closePanel(false);
      return;
    }
    shell.classList.remove("feedback-open");
    const fb = document.querySelector("#feedback");
    if (fb) fb.hidden = true;
    const fbBtn = rail.querySelector("#feedback-open");
    if (fbBtn) fbBtn.classList.remove("active");

    shell.classList.add("hud-open");
    button.classList.add("active");
    panel.hidden = false;
    render();
    try {
      await fetchState(true);
      if (page === 1 || page === 2) await refreshPreview();
      render();
      if (hudState?.config_error) note(hudState.config_error, true);
      startPoll();
    } catch (e) {
      note(e.message, true);
    }
  };

  rail.addEventListener("click", ev => {
    if (!panel.hidden && !button.contains(ev.target)) closePanel(false);
  }, true);

  panel.addEventListener("input", ({ target: el }) => {
    if (!cfg) return;
    if (el.dataset.hbind) {
      const parts = el.dataset.hbind.split(".");
      const key = parts.pop();
      let obj = cfg.hud;
      for (const p of parts) {
        obj[p] = obj[p] || {};
        obj = obj[p];
      }
      if (el.type === "checkbox") obj[key] = el.checked;
      else if (el.tagName === "SELECT") obj[key] = el.value;
      else if (!Number.isNaN(el.valueAsNumber)) obj[key] = el.valueAsNumber;
      if (el.type === "range" && el.nextElementSibling) {
        el.nextElementSibling.value = key === "iconSize" ? `${obj[key]}px` : `${Math.round(obj[key] * 100)}%`;
      }
      dirty = true;
      note("HUD 设置已修改，点击「保存更改」生效");
      return;
    }
    if (el.dataset.preview) {
      const k = el.dataset.preview;
      if (k === "theme-variant") {
        const [th, vr] = el.value.split(":");
        previewOpts.theme = th;
        previewOpts.variant = vr || "";
      } else if (el.type === "checkbox") {
        previewOpts[k] = el.checked;
      } else if (k === "build_tool_group") {
        previewOpts[k] = Number(el.value) || 0;
      } else if (el.type === "range") {
        previewOpts[k] = el.valueAsNumber;
        if (el.nextElementSibling) el.nextElementSibling.value = `${Math.round(el.valueAsNumber * 100)}%`;
      } else {
        previewOpts[k] = el.value;
      }
      refreshPreviewAndRender();
      return;
    }
    if (el.dataset.edlay) {
      pushUndo();
      const lay = activeLayoutObj();
      const k = el.dataset.edlay;
      lay[k] = el.tagName === "SELECT" ? el.value : (Number.isNaN(el.valueAsNumber) ? lay[k] : el.valueAsNumber);
      dirty = true;
      refreshPreviewAndRender();
      return;
    }
    if (el.dataset.edov && selectedItemId) {
      const k = el.dataset.edov;
      const val = el.valueAsNumber;
      if (Number.isNaN(val)) return;
      pushUndo();
      const lay = activeLayoutObj();
      lay.elementOverrides = lay.elementOverrides || {};
      lay.elementOverrides[selectedItemId] = { ...(lay.elementOverrides[selectedItemId] || {}), [k]: val };
      dirty = true;
      refreshPreviewAndRender();
    }
  });

  panel.addEventListener("change", async ({ target: el }) => {
    if (el.id === "hud-editor-scene") {
      editorScene = el.value;
      selectedItemId = "";
      await refreshPreviewAndRender();
    } else if (el.id === "hud-debug-scene") {
      try {
        await apiPost("/api/hud/scene", { scene: el.value || null });
        await fetchState(false);
        note(el.value ? `已钉住场景：${el.value}` : "已恢复自动场景推导");
      } catch (e) {
        note(e.message, true);
      }
    } else if (el.id === "hud-import-file" && el.files.length) {
      try {
        const text = await el.files[0].text();
        const json = JSON.parse(text);
        pushUndo();
        const res = await apiPost("/api/hud/layout/import", json);
        cfg = clone(res.config);
        dirty = false;
        await refreshPreviewAndRender("已导入并保存 HUD 布局");
      } catch (e) {
        note("导入布局失败：" + e.message, true);
      } finally {
        el.value = "";
      }
    }
  });

  panel.addEventListener("click", async ev => {
    const btn = ev.target.closest("button");
    if (!btn) return;
    if (btn.dataset.hpage !== undefined) {
      page = Number(btn.dataset.hpage);
      panel.scrollTop = 0;
      if (page === 1 || page === 2) await refreshPreview();
      render();
      startPoll();
      return;
    }
    if (btn.dataset.unhide) {
      pushUndo();
      const lay = activeLayoutObj();
      lay.hiddenActions = (lay.hiddenActions || []).filter(x => x !== btn.dataset.unhide);
      dirty = true;
      await refreshPreviewAndRender("已恢复隐藏的提示");
      return;
    }
    if (btn.dataset.align && selectedItemId) {
      pushUndo();
      const lay = activeLayoutObj();
      lay.elementOverrides = lay.elementOverrides || {};
      const cur = { ...(lay.elementOverrides[selectedItemId] || { normX: 0.85, normY: 0.8 }) };
      const a = btn.dataset.align;
      if (a === "left") cur.normX = 0.12;
      else if (a === "center") cur.normX = 0.50;
      else if (a === "right") cur.normX = 0.88;
      else if (a === "top") cur.normY = 0.12;
      else if (a === "bottom") cur.normY = 0.88;
      lay.elementOverrides[selectedItemId] = cur;
      dirty = true;
      await refreshPreviewAndRender("已对齐选中元素");
      return;
    }
    const op = btn.dataset.hop;
    if (!op) return;
    try {
      if (op === "close") {
        closePanel(true);
      } else if (op === "save") {
        const res = await apiPost("/api/hud/config", cfg);
        cfg = clone(res.config);
        dirty = false;
        await fetchState(false);
        if (page === 1 || page === 2) await refreshPreview();
        render();
        note("HUD 设置与布局已保存并同步");
      } else if (op === "reset") {
        if (!confirm("恢复全部 HUD 设置与布局为默认值？原有键位映射不受影响。")) return;
        const res = await apiPost("/api/hud/reset", {});
        cfg = clone(res.config);
        dirty = false;
        undoStack = [];
        redoStack = [];
        await refreshPreviewAndRender("已恢复默认 HUD 配置");
      } else if (op === "toggle-overlay-edit") {
        const next = !hudState?.edit_mode;
        const res = await apiPost("/api/hud/edit", { active: next });
        hudState.edit_mode = !!res.edit_mode;
        render();
        note(res.edit_mode ? "已开启游戏内覆盖层编辑模式（可按 ESC 随时退出）" : "已退出覆盖层编辑并恢复鼠标穿透");
      } else if (op === "reload-templates") {
        const res = await apiPost("/api/hud/templates/reload", {});
        await fetchState(false);
        render();
        note(`已重新加载本地 UI 模板，共 ${res.count} 个`);
      } else if (op === "undo") {
        doUndo();
      } else if (op === "redo") {
        doRedo();
      } else if (op === "clear-overrides") {
        pushUndo();
        activeLayoutObj().elementOverrides = {};
        dirty = true;
        await refreshPreviewAndRender("已清除元素自由定位，恢复锚点流式排版");
      } else if (op === "toggle-hide-item" && selectedItemId) {
        pushUndo();
        const lay = activeLayoutObj();
        const set = new Set(lay.hiddenActions || []);
        if (set.has(selectedItemId)) set.delete(selectedItemId);
        else set.add(selectedItemId);
        lay.hiddenActions = [...set];
        selectedItemId = "";
        dirty = true;
        await refreshPreviewAndRender("已更新提示显示状态");
      } else if (op === "add-custom") {
        const label = ($("#hud-custom-label")?.value || "").trim();
        const phys = $("#hud-custom-btn")?.value || "FACE_SOUTH";
        if (!label) { note("请先输入自定义提示文字", true); return; }
        pushUndo();
        const lay = activeLayoutObj();
        lay.customPrompts = lay.customPrompts || [];
        lay.customPrompts.push({
          id: "custom-" + Date.now().toString(36),
          label,
          actionId: "",
          buttons: [phys],
          scene: editorScene === "ALL" ? "ALL" : editorScene.toUpperCase(),
          normX: 0.84,
          normY: 0.50,
          scale: 1.0,
          opacity: 1.0,
          visible: true,
        });
        dirty = true;
        await refreshPreviewAndRender("已添加自定义提示，可直接在画布上拖动定位");
      } else if (op === "delete-custom" && selectedItemId) {
        pushUndo();
        const lay = activeLayoutObj();
        lay.customPrompts = (lay.customPrompts || []).filter(c => c.id !== selectedItemId);
        selectedItemId = "";
        dirty = true;
        await refreshPreviewAndRender("已删除自定义提示");
      } else if (op === "export-layout") {
        const res = await apiPost("/api/hud/layout/export", {});
        const blob = new Blob([JSON.stringify(res.export, null, 2)], { type: "application/json" });
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = "petitpad-hud-layout.json";
        a.click();
        URL.revokeObjectURL(a.href);
        note("已导出布局文件 petitpad-hud-layout.json");
      } else if (op === "import-layout-btn") {
        $("#hud-import-file")?.click();
      }
    } catch (e) {
      note(e.message, true);
    }
  });

  const params = new URLSearchParams(location.search);
  if (params.get("view") === "hud") {
    const p = Number(params.get("page"));
    if (Number.isInteger(p) && p >= 0 && p < pages.length) page = p;
    button.click();
  }
})();
