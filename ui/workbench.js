/* ============================================================
   三套 Steam 极简线稿控制器档案 + 完整《星布谷地》动作目录
   ============================================================ */
const PS_BODY = "M308 92 L452 92 C492 92 528 98 548 116 C572 138 588 184 598 242 C606 290 612 340 600 374 C592 396 574 406 554 402 C536 398 524 382 514 358 C502 328 490 296 468 282 C452 273 420 274 380 274 C340 274 308 273 292 282 C270 296 258 328 246 358 C236 382 224 398 206 402 C186 406 168 396 160 374 C148 340 154 290 162 242 C172 184 188 138 212 116 C232 98 268 92 308 92 Z";
const XBOX_BODY = "M380 94 C332 94 286 100 248 114 C214 127 188 156 176 202 C164 250 156 298 164 344 C170 378 192 396 220 392 C246 388 264 366 280 332 C294 302 308 282 326 276 C348 270 412 270 434 276 C452 282 466 302 480 332 C496 366 514 388 540 392 C568 396 590 378 596 344 C604 298 596 250 584 202 C572 156 546 127 512 114 C474 100 428 94 380 94 Z";
const SWITCH_BODY = "M380 96 C334 96 292 102 256 116 C220 130 194 160 184 204 C174 248 168 296 174 342 C179 376 202 396 230 392 C256 388 274 366 288 334 C300 306 312 288 328 281 C348 274 412 274 432 281 C448 288 460 306 472 334 C486 366 504 388 530 392 C558 396 581 376 586 342 C592 296 586 248 576 204 C566 160 540 130 504 116 C468 102 426 96 380 96 Z";

const DEFAULT_ACTIONS = [
  {id:"use_tool", name:"使用手持工具", group:"core", key_label:"鼠标左键", mode:"hold", default_chord:"r2"},
  {id:"sprint", name:"冲刺 / 取消冲刺", group:"core", key_label:"鼠标右键", mode:"tap", default_chord:"l1"},
  {id:"interact", name:"交互 / 拾取", group:"core", key_label:"F", mode:"hold", default_chord:"south"},
  {id:"confirm_click", name:"确认点击", group:"core", key_label:"鼠标左键", mode:"tap", default_chord:"south"},
  {id:"vault", name:"翻越 / 跳跃", group:"core", key_label:"Space", mode:"hold", default_chord:"south"},
  {id:"close_ui", name:"关闭当前界面 / 返回 / 手机", group:"core", key_label:"Esc", mode:"tap", default_chord:"east"},
  {id:"context_exit", name:"场景按钮（长按 B）", group:"core", key_label:"右上角按钮", mode:"long", default_chord:"east"},
  {id:"slow_walk", name:"慢走（按住 RB）", group:"core", key_label:"LeftCtrl", mode:"long", default_chord:"r1"},
  {id:"meal", name:"便携餐食", group:"core", key_label:"Z", mode:"hold", default_chord:"dpad_down"},
  {id:"show_mouse", name:"鼠标模式", group:"core", key_label:"鼠标", mode:"tap", default_chord:"r3"},
  {id:"stow_tool", name:"快速收起工具", group:"core", key_label:"R", mode:"tap", default_chord:"back"},
  {id:"tool_wheel", name:"工具环", group:"menu", key_label:"Tab", mode:"hold", default_chord:"l2"},
  {id:"bag", name:"背包", group:"menu", key_label:"E", mode:"tap", default_chord:"west|r1+west"},
  {id:"phone", name:"手机（独立 Esc）", group:"menu", key_label:"Esc", mode:"long", default_chord:""},
  {id:"map", name:"地图", group:"menu", key_label:"M", mode:"tap", default_chord:"dpad_up"},
  {id:"camera", name:"相机", group:"menu", key_label:"C", mode:"tap", default_chord:"dpad_right"},
  {id:"emote", name:"表情动作", group:"menu", key_label:"Q", mode:"long", default_chord:"dpad_up"},
  {id:"starbay", name:"星湾", group:"menu", key_label:"X", mode:"tap", default_chord:"l1+dpad_up"},
  {id:"guidebook", name:"生活指南", group:"menu", key_label:"G", mode:"tap", default_chord:"l1+dpad_down"},
  {id:"lomi_trace", name:"络米足迹", group:"menu", key_label:"L", mode:"tap", default_chord:"l1+dpad_left"},
  {id:"memo", name:"备忘录", group:"menu", key_label:"J", mode:"tap", default_chord:"l1+dpad_right"},
  {id:"chat", name:"聊天打字", group:"menu", key_label:"Enter", mode:"tap", default_chord:"l1+north"},
  {id:"wheel_up", name:"滚轮上", group:"core", key_label:"滚轮↑", mode:"hold", default_chord:"r1+dpad_up"},
  {id:"wheel_down", name:"滚轮下", group:"core", key_label:"滚轮↓", mode:"hold", default_chord:"r1+dpad_down"},
  {id:"activity_center", name:"活动中心", group:"menu", key_label:"F2", mode:"tap", default_chord:"start"},
  {id:"star_sea", name:"星海唤舟", group:"menu", key_label:"F3", mode:"tap", default_chord:"r1"},
  {id:"planet_build", name:"星球建设", group:"menu", key_label:"K", mode:"tap", default_chord:"north"},
  {id:"precision_plant", name:"精准种植 / 种植模式切换", group:"menu", key_label:"T", mode:"tap", default_chord:"dpad_left"},
  {id:"dig_soil", name:"挖土（种植模式）", group:"core", key_label:"1", mode:"tap", default_chord:"l1+west"},
  {id:"sow_seed", name:"撒种（种植模式）", group:"core", key_label:"2", mode:"tap", default_chord:"l1+south"},
  {id:"water_crop", name:"浇水（种植模式）", group:"core", key_label:"3", mode:"tap", default_chord:"l1+east"},
  {id:"build_toggle", name:"切换建造模式（长按←）", group:"build", key_label:"", mode:"long", default_chord:"dpad_left"},
  {id:"build_rotate", name:"旋转物体 / 旋转印花（长按↑）", group:"build", key_label:"E", mode:"long", default_chord:""},
  {id:"build_focus", name:"找角度回到物体", group:"build", key_label:"F", mode:"tap", default_chord:""},
  {id:"build_reclaim", name:"回收物品 / 捡取掉落物", group:"build", key_label:"R", mode:"tap", default_chord:""},
  {id:"build_tool_1", name:"工具 1（铺路 / 布置 / 加高）", group:"build", key_label:"1", mode:"tap", default_chord:""},
  {id:"build_tool_2", name:"工具 2（清除 / 删除 / 降低）", group:"build", key_label:"2", mode:"tap", default_chord:""},
  {id:"build_tool_3", name:"工具 3（修整边缘）", group:"build", key_label:"3", mode:"tap", default_chord:""},
  {id:"build_tool_4", name:"工具 4（移动物品）", group:"build", key_label:"4", mode:"tap", default_chord:""},
  {id:"build_river_1", name:"河流·布置（池塘 / 河流）", group:"build", key_label:"1", mode:"tap", default_chord:""},
  {id:"build_river_2", name:"河流·删除（移除水体）", group:"build", key_label:"2", mode:"tap", default_chord:""},
  {id:"build_river_3", name:"河流·修整边缘", group:"build", key_label:"3", mode:"tap", default_chord:""},
  {id:"build_hill_1", name:"山体·布置（加高地形）", group:"build", key_label:"1", mode:"tap", default_chord:""},
  {id:"build_hill_2", name:"山体·删除（降低地形）", group:"build", key_label:"2", mode:"tap", default_chord:""},
  {id:"build_hill_3", name:"山体·修整边缘", group:"build", key_label:"3", mode:"tap", default_chord:""},
  {id:"build_tool_cycle", name:"切换工具组（点按 RB）", group:"build", key_label:"", mode:"tap", default_chord:""},
  {id:"build_undo", name:"撤销（RB+LT）", group:"build", key_label:"Ctrl+Z", mode:"tap", default_chord:""},
  {id:"build_redo", name:"重做（RB+RT）", group:"build", key_label:"Ctrl+Shift+Z", mode:"tap", default_chord:""}
];

const BUILD_GROUPS = ["道路 / 印花", "河流", "山体"];

// 建造模式的默认覆盖层：只列差异键，运行时叠加到普通绑定上。
const DEFAULT_BUILD_OVERRIDES = {
  build_toggle:"dpad_left", build_rotate:"dpad_up", build_focus:"north", build_reclaim:"west",
  // 三组工具统一十字键点按，靠 build_tool_group 只激活当前组。
  build_tool_1:"dpad_up", build_tool_2:"dpad_down", build_tool_3:"dpad_right", build_tool_4:"l1+dpad_up",
  build_river_1:"dpad_up", build_river_2:"dpad_down", build_river_3:"dpad_right",
  build_hill_1:"dpad_up", build_hill_2:"dpad_down", build_hill_3:"dpad_right",
  build_tool_cycle:"r1", build_undo:"r1+l2", build_redo:"r1+r2",
  wheel_up:"r1+dpad_up", wheel_down:"r1+dpad_down",
  bag:"", planet_build:"", precision_plant:"", map:"", emote:"", meal:"", camera:"", starbay:"",
  dig_soil:"", sow_seed:"", water_crop:"", star_sea:"", context_exit:"", slow_walk:""
};

const MODELS = {
  xbox: {
    shortName: "Xbox / 国产", seg: "Xbox / 国产",
    name: "Xbox Wireless Controller", vendor: "Microsoft / 国产 XInput",
    sub: "Xbox 布局 · 兼容飞智 / 北通 / 小鸡 / 八位堂等国产手柄",
    usbLabel: "XInput · Xbox 布局",
    shell: "xbox",
    face: {south:"A", east:"B", west:"X", north:"Y"},
    sticks: {left:[266,172], right:[442,238]},
    dpad: [314,238],
    faceCenter: [502,172],
    gear: ["LB","RB","LT","RT"],
    labels: {south:"A", east:"B", west:"X", north:"Y", l1:"LB", r1:"RB", l2:"LT", r2:"RT", l3:"LS", r3:"RS", back:"View", start:"Menu", guide:"Xbox", share:"Share", touchpad:"Pad", dpad_up:"↑", dpad_down:"↓", dpad_left:"←", dpad_right:"→"}
  },
  playstation: {
    shortName: "DualSense", seg: "DualSense",
    name: "DualSense Wireless Controller", vendor: "Sony",
    sub: "PlayStation 布局 · USB / 蓝牙原生 HID + 触控板双模",
    usbLabel: "Native HID · Sony",
    shell: "playstation",
    face: {south:"cross", east:"circle", west:"square", north:"triangle"},
    sticks: {left:[314,238], right:[446,238]},
    dpad: [238,178],
    faceCenter: [522,178],
    gear: ["L1","R1","L2","R2"],
    labels: {south:"×", east:"○", west:"□", north:"△", l1:"L1", r1:"R1", l2:"L2", r2:"R2", l3:"L3", r3:"R3", back:"Create", start:"Options", guide:"PS", share:"Mute", touchpad:"触控板", dpad_up:"↑", dpad_down:"↓", dpad_left:"←", dpad_right:"→"}
  },
  switch: {
    shortName: "Switch Pro", seg: "Switch Pro",
    name: "Nintendo Switch Pro Controller", vendor: "Nintendo",
    sub: "任天堂布局 · A 在右、B 在下 · 原生 HID 直连",
    usbLabel: "Native HID · Nintendo",
    shell: "switch",
    face: {south:"B", east:"A", west:"Y", north:"X"},
    sticks: {left:[270,172], right:[442,238]},
    dpad: [316,238],
    faceCenter: [500,172],
    gear: ["L","R","ZL","ZR"],
    labels: {south:"B", east:"A", west:"Y", north:"X", l1:"L", r1:"R", l2:"ZL", r2:"ZR", l3:"LS", r3:"RS", back:"−", start:"+", guide:"Home", share:"Capture", touchpad:"Pad", dpad_up:"↑", dpad_down:"↓", dpad_left:"←", dpad_right:"→"}
  }
};

/* ============================================================
   Steam 风格极简技术线稿 SVG 渲染器（含 DualSense 实时触控板可视化）
   ============================================================ */
const STROKE_INK = "#163056";
const STROKE_SEAM = "#89A5C7";
const ACCENT_RING = "#1660D6";

function pressedRing(cx, cy, r){
  return `<circle class="ring" cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="${ACCENT_RING}" stroke-width="2.2"/>`;
}

function psSymbol(kind, cx, cy, s, color){
  const col = color || STROKE_INK;
  const cls = color ? "" : ` class="wf-glyph"`;
  const st = `fill="none" stroke="${col}" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round"`;
  switch(kind){
    case "triangle":
      return `<path${cls} d="M${cx} ${cy - s * 0.9} L${cx + s * 0.92} ${cy + s * 0.66} L${cx - s * 0.92} ${cy + s * 0.66} Z" ${st}/>`;
    case "circle":
      return `<circle${cls} cx="${cx}" cy="${cy}" r="${s * 0.84}" ${st}/>`;
    case "square":
      return `<rect${cls} x="${cx - s * 0.72}" y="${cy - s * 0.72}" width="${s * 1.44}" height="${s * 1.44}" rx="1.2" ${st}/>`;
    default:
      return `<path${cls} d="M${cx - s * 0.7} ${cy - s * 0.7} L${cx + s * 0.7} ${cy + s * 0.7} M${cx + s * 0.7} ${cy - s * 0.7} L${cx - s * 0.7} ${cy + s * 0.7}" ${st}/>`;
  }
}

function wfStick(name, cx, cy, r){
  return `<g class="stick" data-stick="${name}">
    <circle cx="${cx}" cy="${cy}" r="${r + 2}" fill="#F8FAFD" stroke="${STROKE_INK}" stroke-width="1.4"/>
    <circle class="stickring" cx="${cx}" cy="${cy}" r="${r + 5.5}" fill="none" stroke="${ACCENT_RING}" stroke-width="2"/>
    <g class="cap" data-cx="${cx}" data-cy="${cy}">
      <circle class="wf-stick-cap" cx="${cx}" cy="${cy}" r="${r - 4.5}" fill="#FFFFFF" stroke="${STROKE_INK}" stroke-width="1.6"/>
      <circle cx="${cx}" cy="${cy}" r="${r - 10.5}" fill="none" stroke="${STROKE_SEAM}" stroke-width="1.2"/>
    </g>
    <g class="btn" data-act="${name === "left" ? "l3" : "r3"}">
      <circle cx="${cx}" cy="${cy}" r="${r * 0.52}" fill="transparent"/>
    </g>
  </g>`;
}

function wfFaceButton(cx, cy, r, act, spec, isPS){
  const inner = isPS
    ? psSymbol(spec, cx, cy, r * 0.56)
    : `<text class="wf-glyph-fill" x="${cx}" y="${cy + r * 0.36}" text-anchor="middle" font-size="${Math.round(r * 0.96)}" font-weight="700" font-family="inherit">${spec}</text>`;
  return `<g class="btn" data-act="${act}">
    ${pressedRing(cx, cy, r + 4.5)}
    <circle class="wf-shape" cx="${cx}" cy="${cy}" r="${r}" stroke-width="1.6"/>
    ${inner}
  </g>`;
}

function wfDpadDualSense(cx, cy){
  const up = `M${cx - 8} ${cy - 32} Q${cx} ${cy - 34} ${cx + 8} ${cy - 32} Q${cx + 11} ${cy - 31} ${cx + 11} ${cy - 26} L${cx + 11} ${cy - 15} L${cx} ${cy - 6} L${cx - 11} ${cy - 15} L${cx - 11} ${cy - 26} Q${cx - 11} ${cy - 31} ${cx - 8} ${cy - 32} Z`;
  const down = `M${cx - 8} ${cy + 32} Q${cx} ${cy + 34} ${cx + 8} ${cy + 32} Q${cx + 11} ${cy + 31} ${cx + 11} ${cy + 26} L${cx + 11} ${cy + 15} L${cx} ${cy + 6} L${cx - 11} ${cy + 15} L${cx - 11} ${cy + 26} Q${cx - 11} ${cy + 31} ${cx - 8} ${cy + 32} Z`;
  const left = `M${cx - 32} ${cy - 8} Q${cx - 34} ${cy} ${cx - 32} ${cy + 8} Q${cx - 31} ${cy + 11} ${cx - 26} ${cy + 11} L${cx - 15} ${cy + 11} L${cx - 6} ${cy} L${cx - 15} ${cy - 11} L${cx - 26} ${cy - 11} Q${cx - 31} ${cy - 11} ${cx - 32} ${cy - 8} Z`;
  const right = `M${cx + 32} ${cy - 8} Q${cx + 34} ${cy} ${cx + 32} ${cy + 8} Q${cx + 31} ${cy + 11} ${cx + 26} ${cy + 11} L${cx + 15} ${cy + 11} L${cx + 6} ${cy} L${cx + 15} ${cy - 11} L${cx + 26} ${cy - 11} Q${cx + 31} ${cy - 11} ${cx + 32} ${cy - 8} Z`;
  return `<g class="dpad">
    <g class="btn" data-act="dpad_up">
      <path class="wf-shape" d="${up}" stroke-width="1.5" stroke-linejoin="round"/>
      <polygon class="wf-glyph-fill" points="${cx},${cy - 25} ${cx + 3.2},${cy - 20} ${cx - 3.2},${cy - 20}"/>
    </g>
    <g class="btn" data-act="dpad_down">
      <path class="wf-shape" d="${down}" stroke-width="1.5" stroke-linejoin="round"/>
      <polygon class="wf-glyph-fill" points="${cx},${cy + 25} ${cx + 3.2},${cy + 20} ${cx - 3.2},${cy + 20}"/>
    </g>
    <g class="btn" data-act="dpad_left">
      <path class="wf-shape" d="${left}" stroke-width="1.5" stroke-linejoin="round"/>
      <polygon class="wf-glyph-fill" points="${cx - 25},${cy} ${cx - 20},${cy - 3.2} ${cx - 20},${cy + 3.2}"/>
    </g>
    <g class="btn" data-act="dpad_right">
      <path class="wf-shape" d="${right}" stroke-width="1.5" stroke-linejoin="round"/>
      <polygon class="wf-glyph-fill" points="${cx + 25},${cy} ${cx + 20},${cy - 3.2} ${cx + 20},${cy + 3.2}"/>
    </g>
  </g>`;
}

function wfDpadCross(cx, cy, dish){
  const arm = 16, half = 24;
  const cross = `M${cx - arm/2} ${cy - half} h${arm} v${half - arm/2} h${half - arm/2} v${arm}
    h-${half - arm/2} v${half - arm/2} h-${arm} v-${half - arm/2} h-${half - arm/2} v-${arm}
    h${half - arm/2} Z`;
  const dirs = [
    ["dpad_up", cx, cy - 16.5, `${cx},${cy - 20} ${cx + 3},${cy - 15} ${cx - 3},${cy - 15}`],
    ["dpad_down", cx, cy + 16.5, `${cx},${cy + 20} ${cx + 3},${cy + 15} ${cx - 3},${cy + 15}`],
    ["dpad_left", cx - 16.5, cy, `${cx - 20},${cy} ${cx - 15},${cy - 3} ${cx - 15},${cy + 3}`],
    ["dpad_right", cx + 16.5, cy, `${cx + 20},${cy} ${cx + 15},${cy - 3} ${cx + 15},${cy + 3}`]
  ];
  return `<g class="dpad">
    ${dish ? `<circle cx="${cx}" cy="${cy}" r="27" fill="#F8FAFD" stroke="${STROKE_INK}" stroke-width="1.4"/>` : ""}
    <path d="${cross}" fill="#FFFFFF" stroke="${STROKE_INK}" stroke-width="1.5" stroke-linejoin="round"/>
    ${dish ? `<circle cx="${cx}" cy="${cy}" r="6" fill="none" stroke="${STROKE_SEAM}" stroke-width="1.1"/>` : ""}
    ${dirs.map(([act, px, py, pts]) => `<g class="btn" data-act="${act}">
      ${pressedRing(px, py, 8.5)}
      <circle class="wf-shape" cx="${px}" cy="${py}" r="7.5" stroke-width="0" opacity="0.01"/>
      <polygon class="wf-glyph-fill" points="${pts}"/>
    </g>`).join("")}
  </g>`;
}

function wfShoulders(shell, gear){
  if(shell === "playstation"){
    return `
      <g class="btn" data-act="l2">
        <path class="wf-soft" d="M224 89 C244 74 274 71 294 84 L290 94 C268 88 242 90 220 100 Z" stroke-width="1.5" stroke-linejoin="round"/>
        <text class="wf-glyph-fill" x="256" y="74" text-anchor="middle" font-size="10" font-weight="700" opacity=".68">${gear[2]}</text>
      </g>
      <g class="btn" data-act="r2">
        <path class="wf-soft" d="M536 89 C516 74 486 71 466 84 L470 94 C492 88 518 90 540 100 Z" stroke-width="1.5" stroke-linejoin="round"/>
        <text class="wf-glyph-fill" x="504" y="74" text-anchor="middle" font-size="10" font-weight="700" opacity=".68">${gear[3]}</text>
      </g>
      <g class="btn" data-act="l1">
        <path class="wf-shape" d="M214 108 C236 93 268 87 298 89 L298 99 C270 98 242 103 220 116 Z" stroke-width="1.6" stroke-linejoin="round"/>
      </g>
      <g class="btn" data-act="r1">
        <path class="wf-shape" d="M546 108 C524 93 492 87 462 89 L462 99 C490 98 518 103 540 116 Z" stroke-width="1.6" stroke-linejoin="round"/>
      </g>`;
  }
  return `
    <g class="btn" data-act="l2">
      <path class="wf-soft" d="M232 95 C252 78 286 74 312 85 L306 98 C280 92 252 96 228 108 Z" stroke-width="1.5" stroke-linejoin="round"/>
      <text class="wf-glyph-fill" x="270" y="75" text-anchor="middle" font-size="10" font-weight="700" opacity=".68">${gear[2]}</text>
    </g>
    <g class="btn" data-act="r2">
      <path class="wf-soft" d="M528 95 C508 78 474 74 448 85 L454 98 C480 92 508 96 532 108 Z" stroke-width="1.5" stroke-linejoin="round"/>
      <text class="wf-glyph-fill" x="490" y="75" text-anchor="middle" font-size="10" font-weight="700" opacity=".68">${gear[3]}</text>
    </g>
    <g class="btn" data-act="l1">
      <path class="wf-shape" d="M218 118 C242 98 278 90 314 91 L312 103 C280 102 250 109 226 126 Z" stroke-width="1.6" stroke-linejoin="round"/>
    </g>
    <g class="btn" data-act="r1">
      <path class="wf-shape" d="M542 118 C518 98 482 90 446 91 L448 103 C480 102 510 109 534 126 Z" stroke-width="1.6" stroke-linejoin="round"/>
    </g>`;
}

function buildPad(kind){
  const safeKind = MODELS[kind] ? kind : "xbox";
  const m = MODELS[safeKind];
  const shell = m.shell;
  const path = shell === "playstation" ? PS_BODY : shell === "switch" ? SWITCH_BODY : XBOX_BODY;
  const [fx, fy] = m.faceCenter;
  const off = 29;
  const isPS = shell === "playstation";

  let seams = "";
  let details = "";
  let centerBtns = "";

  if(isPS){
    seams = `
      <path d="M298 94 C304 148 310 184 302 204 C280 226 248 256 232 306 C218 346 210 376 202 399"
        fill="none" stroke="${STROKE_SEAM}" stroke-width="1.3" stroke-linecap="round"/>
      <path d="M462 94 C456 148 450 184 458 204 C480 226 512 256 528 306 C542 346 550 376 558 399"
        fill="none" stroke="${STROKE_SEAM}" stroke-width="1.3" stroke-linecap="round"/>`;
    const dots5 = [364,372,380,388,396].map(x => `<circle cx="${x}" cy="209" r="1.9" fill="none" stroke="${STROKE_SEAM}" stroke-width="1"/>`).join("");
    const dots4 = [368,376,384,392].map(x => `<circle cx="${x}" cy="217" r="1.9" fill="none" stroke="${STROKE_SEAM}" stroke-width="1"/>`).join("");
    details = `
      <g class="btn" data-act="touchpad" id="svgTouchpad">
        <path class="wf-soft" d="M308 92 H452 L444 176 C442 188 434 195 420 195 H340 C326 195 318 188 316 176 Z"
          stroke-width="1.45" stroke-linejoin="round"/>
        <line x1="311" y1="108" x2="315" y2="168" stroke="#6BB6FF" stroke-width="2" stroke-linecap="round" opacity=".8"/>
        <line x1="449" y1="108" x2="445" y2="168" stroke="#6BB6FF" stroke-width="2" stroke-linecap="round" opacity=".8"/>
        <g id="tpMouseGuides" opacity="0">
          <line x1="380" y1="102" x2="380" y2="186" stroke="#8FBDF2" stroke-width="1.1" stroke-dasharray="3 3"/>
          <text x="348" y="148" text-anchor="middle" font-size="10" font-weight="600" fill="#4A7BB8">左键</text>
          <text x="412" y="148" text-anchor="middle" font-size="10" font-weight="600" fill="#4A7BB8">右键</text>
        </g>
        <g id="tpGestureGuides" opacity="0.62">
          <text x="380" y="113" text-anchor="middle" font-size="9" font-weight="600" fill="#6D7D94" id="tpHintUp">↑ 地图</text>
          <text x="380" y="185" text-anchor="middle" font-size="9" font-weight="600" fill="#6D7D94" id="tpHintDown">↓ 相机</text>
          <text x="344" y="148" text-anchor="middle" font-size="9" font-weight="600" fill="#6D7D94" id="tpHintLeft">← 足迹</text>
          <text x="416" y="148" text-anchor="middle" font-size="9" font-weight="600" fill="#6D7D94" id="tpHintRight">备忘 →</text>
        </g>
        <circle id="tpFinger" cx="380" cy="144" r="6" fill="#1660D6" stroke="#FFFFFF" stroke-width="2" opacity="0"/>
      </g>
      <g>${dots5}${dots4}</g>`;
    centerBtns = `
      <g class="btn" data-act="back" transform="rotate(-12 286 126)">
        ${pressedRing(286, 126, 11.5)}
        <rect class="wf-shape" x="281.5" y="116.5" width="9" height="19" rx="4.5" stroke-width="1.5"/>
      </g>
      <g class="btn" data-act="start" transform="rotate(12 474 126)">
        ${pressedRing(474, 126, 11.5)}
        <rect class="wf-shape" x="469.5" y="116.5" width="9" height="19" rx="4.5" stroke-width="1.5"/>
      </g>
      <g class="btn" data-act="guide">
        ${pressedRing(380, 241, 17)}
        <circle class="wf-shape" cx="380" cy="241" r="13" stroke-width="1.6"/>
        <text class="wf-glyph-fill" x="380" y="244.8" text-anchor="middle" font-size="10" font-weight="800" letter-spacing=".4">PS</text>
      </g>
      <g class="btn" data-act="share">
        ${pressedRing(380, 263, 10)}
        <rect class="wf-shape" x="369" y="260.2" width="22" height="5.6" rx="2.8" stroke-width="1.4"/>
      </g>`;
  } else if(shell === "switch"){
    seams = `
      <path d="M194 176 C214 190 226 208 232 240 C240 284 246 334 264 374"
        fill="none" stroke="${STROKE_SEAM}" stroke-width="1.35" stroke-linecap="round"/>
      <path d="M566 176 C546 190 534 208 528 240 C520 284 514 334 496 374"
        fill="none" stroke="${STROKE_SEAM}" stroke-width="1.35" stroke-linecap="round"/>
      <path d="M256 122 C310 108 450 108 504 122"
        fill="none" stroke="${STROKE_SEAM}" stroke-width="1.15" stroke-linecap="round" opacity=".75"/>`;
    centerBtns = `
      <g class="btn" data-act="back">
        ${pressedRing(342, 154, 12)}
        <circle class="wf-shape" cx="342" cy="154" r="8.5" stroke-width="1.5"/>
        <path class="wf-glyph" d="M338 154 h8" stroke-width="1.6" stroke-linecap="round"/>
      </g>
      <g class="btn" data-act="start">
        ${pressedRing(418, 154, 12)}
        <circle class="wf-shape" cx="418" cy="154" r="8.5" stroke-width="1.5"/>
        <path class="wf-glyph" d="M414 154 h8 M418 150 v8" stroke-width="1.6" stroke-linecap="round"/>
      </g>
      <g class="btn" data-act="share">
        ${pressedRing(346, 192, 11.5)}
        <rect class="wf-shape" x="338.5" y="184.5" width="15" height="15" rx="3" stroke-width="1.5"/>
        <circle class="wf-glyph" cx="346" cy="192" r="3.6" fill="none" stroke-width="1.3"/>
      </g>
      <g class="btn" data-act="guide">
        ${pressedRing(414, 192, 14)}
        <circle class="wf-shape" cx="414" cy="192" r="10.5" stroke-width="1.5"/>
        <path class="wf-glyph" d="M409.5 192.5 L414 188 L418.5 192.5 M411 192 v4.2 h6 v-4.2" fill="none" stroke-width="1.4" stroke-linejoin="round" stroke-linecap="round"/>
      </g>`;
  } else {
    seams = `
      <path d="M214 202 C200 260 198 326 218 386" fill="none" stroke="${STROKE_SEAM}" stroke-width="1.3" stroke-linecap="round"/>
      <path d="M546 202 C560 260 562 326 542 386" fill="none" stroke="${STROKE_SEAM}" stroke-width="1.3" stroke-linecap="round"/>
      <path d="M254 118 C306 104 454 104 506 118" fill="none" stroke="${STROKE_SEAM}" stroke-width="1.15" stroke-linecap="round" opacity=".7"/>`;
    centerBtns = `
      <g class="btn" data-act="guide">
        ${pressedRing(380, 134, 19.5)}
        <circle class="wf-shape" cx="380" cy="134" r="15" stroke-width="1.7"/>
        <path class="wf-glyph" d="M372.5 126.5 C376.5 130 383.5 138 387.5 141.5 M387.5 126.5 C383.5 130 376.5 138 372.5 141.5" fill="none" stroke-width="2" stroke-linecap="round"/>
      </g>
      <g class="btn" data-act="back">
        ${pressedRing(340, 174, 13)}
        <circle class="wf-shape" cx="340" cy="174" r="9.5" stroke-width="1.5"/>
        <rect class="wf-glyph" x="335.8" y="170.6" width="5.2" height="4.4" rx="0.8" fill="none" stroke-width="1.2"/>
        <rect class="wf-shape" x="338.8" y="173.2" width="5.2" height="4.4" rx="0.8" stroke-width="1.2"/>
      </g>
      <g class="btn" data-act="start">
        ${pressedRing(420, 174, 13)}
        <circle class="wf-shape" cx="420" cy="174" r="9.5" stroke-width="1.5"/>
        <path class="wf-glyph" d="M416.2 171.2 h7.6 M416.2 174 h7.6 M416.2 176.8 h7.6" stroke-width="1.35" stroke-linecap="round"/>
      </g>
      <g class="btn" data-act="share">
        ${pressedRing(380, 198, 12)}
        <rect class="wf-shape" x="371" y="192.5" width="18" height="11" rx="5.5" stroke-width="1.45"/>
        <path class="wf-glyph" d="M380 200.2 v-4.6 M377.7 197.6 L380 195.4 L382.3 197.6" fill="none" stroke-width="1.25" stroke-linecap="round" stroke-linejoin="round"/>
      </g>`;
  }

  const faceHtml = Object.entries(m.face).map(([act, spec]) => {
    const pos = {north:[fx, fy - off], east:[fx + off, fy], south:[fx, fy + off], west:[fx - off, fy]}[act];
    return wfFaceButton(pos[0], pos[1], 14.5, act, spec, isPS);
  }).join("");

  const dpadHtml = isPS
    ? wfDpadDualSense(m.dpad[0], m.dpad[1])
    : wfDpadCross(m.dpad[0], m.dpad[1], shell === "xbox");

  return `<svg viewBox="132 58 496 356" role="img" aria-label="${m.name}">
    ${wfShoulders(shell, m.gear)}
    <path d="${path}" fill="#FFFFFF" stroke="${STROKE_INK}" stroke-width="2.1" stroke-linejoin="round"/>
    ${seams}
    ${details}
    ${wfStick("left", m.sticks.left[0], m.sticks.left[1], 27)}
    ${wfStick("right", m.sticks.right[0], m.sticks.right[1], 27)}
    ${dpadHtml}
    ${faceHtml}
    ${centerBtns}
  </svg>`;
}

function avatarIcon(kind){
  const stroke = `fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"`;
  if(kind === "playstation"){
    return `<svg viewBox="0 0 40 40" width="32" height="32">
      <path d="M20 7.5 24.4 15H15.6Z" ${stroke} stroke="#1660D6"/>
      <circle cx="29" cy="20" r="3.6" ${stroke}/>
      <rect x="7.4" y="16.4" width="7.2" height="7.2" rx="1.2" ${stroke}/>
      <path d="M16.8 26.8 23.2 33.2M23.2 26.8 16.8 33.2" ${stroke} stroke="#1660D6"/>
    </svg>`;
  }
  if(kind === "switch"){
    return `<svg viewBox="0 0 40 40" width="32" height="32">
      <rect x="7" y="8" width="11" height="24" rx="5.5" fill="#FFFFFF" stroke="#163056" stroke-width="2"/>
      <rect x="22" y="8" width="11" height="24" rx="5.5" fill="#DCEBFF" stroke="#1660D6" stroke-width="2"/>
      <circle cx="12.5" cy="15.5" r="2.2" fill="#163056"/>
      <circle cx="27.5" cy="24" r="2.2" fill="#1660D6"/>
    </svg>`;
  }
  return `<svg viewBox="0 0 40 40" width="32" height="32">
    <circle cx="20" cy="20" r="13.5" fill="#FFFFFF" stroke="#163056" stroke-width="2"/>
    <path d="M12.5 12.5c4.2 3.6 10.8 10.2 15 15M27.5 12.5c-4.2 3.6-10.8 10.2-15 15" stroke="#1660D6" stroke-width="2.2" stroke-linecap="round"/>
  </svg>`;
}

/* ============================================================
   状态管理、自定义改键录制器 + DualSense 触控板联动
   ============================================================ */
const MODEL_ORDER = ["xbox", "playstation", "switch"];
let currentKind = "playstation";
let follow = true;
let enabled = true;
let actionsCatalog = DEFAULT_ACTIONS;
let bindings = Object.fromEntries(DEFAULT_ACTIONS.map(a => [a.id, a.default_chord]));
let buildOverrides = {...DEFAULT_BUILD_OVERRIDES};
let buildMode = false;
let buildToolGroup = 0;
let touchpadSwipes = {up:"map", down:"camera", left:"lomi_trace", right:"memo"};
let touchpadState = {mode:"gesture", last_event:"", last_event_at:0};
let reading = {pressed: [], left_stick: [0, 0], right_stick: [0, 0], triggers: [0, 0], touch:{active:false,x:0,y:0,click:false}};
let manualPressed = new Set();
let activeActions = new Set();
let padEls = {};
let lastState = null;
let lastConnectedId = "";
let config = {
  deadzone_left: 0.18, deadzone_right: 0.12, sprint_threshold: 0.88,
  trigger_threshold: 0.35, trigger_release: 0.20, trigger_min_hold: 0.08, look_sensitivity: 1.0,
  look_curve: 1.8, look_smoothing: 0.35, mouse_mode_sensitivity: 0.75,
  context_button_right_h: 0.6048, context_button_top_h: 0.035,
  touchpad_sensitivity: 1.0,
  invert_y: false, nintendo_confirm_east: false, target_any_window: false, auto_alt_mouse_mode: true,
  suppress_click_while_tool: true, menu_navigation: false,
  hud_enabled: true, hud_opacity: 1.0
};
// 截屏识别模块是否随包提供：由后端 menu_nav_available 下发，空壳构建为 false。
let menuNavAvailable = true;
// 游戏内按键提示 HUD 是否随包提供：由后端 hud_available 下发（需要 Pillow 与 numpy）。
let hudAvailable = true;

// 按键录制器状态
const capture = {
  actionId: null,
  scope: "normal",    // normal | build：建造键位保存到 build_overrides
  draft: null,        // null=尚未录制, ""=已清空, "south" / "l1+dpad_up"
  firstBtn: null,
  locked: false,
  prevButtons: new Set(),
  waitingClear: false
};

function normalizeKind(kind){
  if(kind === "playstation" || kind === "switch") return kind;
  return "xbox";
}

function renderKeyBadge(btn, isMod){
  const m = MODELS[currentKind];
  const isFace = ["south","east","west","north"].includes(btn);
  if(m.shell === "playstation" && isFace){
    const sym = btn === "south" ? "cross" : btn === "east" ? "circle" : btn === "west" ? "square" : "triangle";
    return `<span class="k round${isMod ? " mod" : ""}"><svg width="13" height="13" viewBox="0 0 16 16"><g>${psSymbol(sym, 8, 8, 5.2, "currentColor")}</g></svg></span>`;
  }
  const txt = m.labels[btn] || btn.toUpperCase();
  return `<span class="k${isFace ? " round" : ""}${isMod ? " mod" : ""}">${txt}</span>`;
}

function renderChordHtml(chord){
  if(!chord) return `<span class="k empty">未绑定</span>`;
  // '|' 分隔一个动作的多个等价组合键，逐个渲染后用 / 连接
  const aliases = chord.split("|").filter(Boolean);
  return aliases.map(alias=>{
    const parts = alias.split("+").filter(Boolean);
    if(parts.length === 2){
      return `${renderKeyBadge(parts[0], true)}<span class="cap-plus">+</span>${renderKeyBadge(parts[1], false)}`;
    }
    return renderKeyBadge(parts[0], false);
  }).join(`<span class="cap-plus"> / </span>`);
}

function drawPad(kind, animate){
  currentKind = normalizeKind(kind);
  const wrap = document.getElementById("padwrap");
  if(animate) wrap.classList.add("swapping");
  wrap.innerHTML = buildPad(currentKind);
  padEls = {
    svg: wrap.querySelector("svg"),
    acts: [...wrap.querySelectorAll("[data-act]")],
    caps: [...wrap.querySelectorAll(".cap")],
    sticks: [...wrap.querySelectorAll(".stick")]
  };
  bindInteractivePreview();
  renderActionLists();
  syncStaticLabels(MODELS[currentKind], lastState && lastState.device);
  syncTouchpadVisuals();
  applyInput();
  if(animate) requestAnimationFrame(() => wrap.classList.remove("swapping"));
}

function bindInteractivePreview(){
  for(const el of padEls.acts){
    const act = el.dataset.act;
    el.addEventListener("pointerdown", e => {
      e.preventDefault();
      if(capture.actionId){
        if(act !== "touchpad" && act !== "guide"){
          captureFromVirtualClick(act);
        }
        return;
      }
      if(act === "touchpad"){
        toggleTouchpadMode();
        return;
      }
      manualPressed.add(act);
      applyInput();
    });
  }
}
window.addEventListener("pointerup", () => { if(manualPressed.size){ manualPressed.clear(); applyInput(); } });
window.addEventListener("pointercancel", () => { if(manualPressed.size){ manualPressed.clear(); applyInput(); } });

function syncStaticLabels(m, liveDevice){
  const useLive = liveDevice && follow && normalizeKind(liveDevice.kind) === currentKind;
  const displayName = useLive ? liveDevice.name : m.name;
  const vendor = useLive && liveDevice.vendor ? liveDevice.vendor : m.vendor;
  const isDomestic = !!(useLive && liveDevice.domestic);

  document.getElementById("modelName").textContent = useLive ? liveDevice.name : m.shortName;
  document.getElementById("modelSub").textContent = isDomestic
    ? `${vendor} · 国产手柄（归属 Xbox 布局）`
    : (useLive ? `${vendor} · ${currentKind === "playstation" ? "PlayStation" : currentKind === "switch" ? "Switch" : "Xbox"} 布局` : m.sub);
  document.getElementById("plateModel").textContent = displayName;
  document.getElementById("plateDomestic").hidden = !isDomestic;
  document.getElementById("tpModeBtn").hidden = currentKind !== "playstation";
  document.getElementById("touchpadSection").style.display = currentKind === "playstation" ? "" : "none";
  document.getElementById("vendor").textContent = vendor;
  document.getElementById("usb").textContent = (useLive && liveDevice.usb_id) ? ("USB " + liveDevice.usb_id) : m.usbLabel;
  document.getElementById("ltName").textContent = m.gear[2];
  document.getElementById("rtName").textContent = m.gear[3];
  document.getElementById("miniLtName").textContent = m.gear[2];
  document.getElementById("miniRtName").textContent = m.gear[3];
  document.getElementById("avatarSvg").innerHTML = avatarIcon(currentKind);
}

function actionName(id){
  const a = actionsCatalog.find(x => x.id === id);
  return a ? a.name : "未绑定";
}

function sharersOf(actionId, chord, table){
  if(!chord) return [];
  const t = table || bindings;
  return actionsCatalog.filter(a => a.id !== actionId && t[a.id] === chord).map(a => a.name);
}

// 建造模式的等效键位表：普通绑定叠加建造覆盖层（与后端 effective_bindings 一致）。
function effectiveBuildBindings(){
  return {...bindings, ...buildOverrides};
}

function renderActionLists(){
  const buildTable = effectiveBuildBindings();
  const makeRow = (spec, table) => {
    const chord = (table || bindings)[spec.id] || "";
    const modeTxt = spec.mode === "hold" ? "按住" : spec.mode === "long" ? "长按" : "点按";
    const isEditing = capture.actionId === spec.id;
    const isHit = activeActions.has(spec.id);
    const sharers = sharersOf(spec.id, chord, table);
    const shareTxt = sharers.length
      ? `<span style="color:var(--sky-strong);font-size:11px;font-weight:600">与 ${sharers.join("、")} 共用</span>` : "";
    return `<button type="button" class="action-row${isEditing ? " editing" : ""}${isHit ? " live-hit" : ""}" data-action-id="${spec.id}" data-scope="${table === buildTable ? "build" : "normal"}">
      <span class="action-meta">
        <strong>${spec.name}</strong>
        <span>${spec.key_label ? spec.key_label + " · " : ""}${modeTxt}${sharers.length ? " · " : ""}${shareTxt}</span>
      </span>
      <span class="chord-caps">${renderChordHtml(chord)}</span>
    </button>`;
  };

  document.getElementById("coreActions").innerHTML = actionsCatalog.filter(a => a.group === "core").map(a => makeRow(a, bindings)).join("");
  document.getElementById("menuActions").innerHTML = actionsCatalog.filter(a => a.group === "menu").map(a => makeRow(a, bindings)).join("");
  const buildHost = document.getElementById("buildActions");
  if(buildHost){
    const groupPrefix = ["build_tool_", "build_river_", "build_hill_"][buildToolGroup];
    const order = {build_toggle:0, build_rotate:1, build_focus:2, build_reclaim:3,
      build_tool_1:4, build_tool_2:5, build_tool_3:6, build_tool_4:7, build_tool_cycle:8,
      build_undo:9, build_redo:10};
    const groups = actionsCatalog.filter(a => a.group === "build").sort((a,b) =>
      (order[a.id] ?? 99) - (order[b.id] ?? 99));
    buildHost.innerHTML = groups.map(a => {
      const isCurrent = buildMode && buildToolGroup > 0 && a.id.startsWith(groupPrefix);
      const row = makeRow(a, buildTable);
      return isCurrent ? row.replace('class="action-row', 'class="action-row live-hit') : row;
    }).join("");
  }
  const badge = document.getElementById("buildModeBadge");
  if(badge){
    badge.textContent = buildMode
      ? `建造 · ${BUILD_GROUPS[buildToolGroup] || "道路 / 印花"}`
      : "普通模式";
    badge.classList.toggle("domestic", buildMode);
  }

  document.querySelectorAll("[data-action-id]").forEach(btn => {
    btn.onclick = () => startCapture(btn.dataset.actionId, btn.dataset.scope === "build");
  });

  renderSwipeSelects();
  renderLayoutTable();
}

/* 页签 4：完整键位对照表，直接读实时绑定，改键后自动刷新。 */
const LAYOUT_NOTES = {
  slow_walk: "一键三态：短按 F3 / 按住慢走 / RB+十字键滚轮",
  interact: "与跳跃叠加在 A / ×（3D 探索不拆开，鼠标/2D 界面自动切为左键确认）",
  confirm_click: "鼠标模式及 2D 界面下按 A / × 直接左键确认；3D 探索持工具时自动防误挥",
  vault: "与交互叠加在 A / ×（3D 探索不拆开）",
  context_exit: "长按 B（≥0.35s）单次点击右上角按钮：星海=回家、拜访星球=离开",
  bag: "X/□ 直按=E；精准种植按住 LB 时用 RB+X 切换底部背包",
  close_ui: "短按 B 发 Esc：关闭当前界面、取消、退出建造或呼出手机（不误用工具）",
  phone: "独立可绑定 Esc 动作，默认已由短按 B 承担",
  map: "十字键↑ 短按；长按为表情动作",
  emote: "十字键↑ 长按（≥0.35 秒）",
  meal: "十字键↓ 按住；长按在背包里加餐",
  star_sea: "RB 短按松开；按住 RB 则慢走",
  wheel_up: "RB 按住 + 十字键↑（推拉拉近）",
  wheel_down: "RB 按住 + 十字键↓（推拉拉远）",
  build_toggle: "长按←进出建造模式；普通模式短按←为种植切换",
  build_rotate: "建造模式长按↑；短按↑为当前工具组工具 1",
  build_reclaim: "建造模式 X/□；普通模式 X 为背包",
  build_focus: "建造模式 Y/△；普通模式 Y 为星球建设",
  build_tool_1: "当前工具组工具 1（↑ 点按）；点按 RB 切组",
  build_river_1: "河流组工具 1（↑ 点按）；需先切到河流组",
  build_hill_1: "山体组工具 1（↑ 点按）；需先切到山体组",
};
function renderLayoutTable(){
  const body = document.getElementById("layoutTableBody");
  if(!body) return;
  const modeTxt = m => m === "hold" ? "按住" : m === "long" ? "长按" : "点按";
  const order = {core:0, menu:1, nav:2, build:3};
  const rows = [...actionsCatalog].sort((a,b) =>
    (order[a.group] ?? 4) - (order[b.group] ?? 4));
  const buildTable = effectiveBuildBindings();
  body.innerHTML = rows.map(a => {
    const chord = (a.group === "build" ? buildTable : bindings)[a.id] || "";
    const note = a.group === "build" ? "[建造模式] " + (LAYOUT_NOTES[a.id] || "") : LAYOUT_NOTES[a.id];
    return `<tr>
      <td>${a.name}${note ? `<span style="display:block;font-size:11px;color:var(--ink-3);font-weight:400;margin-top:2px">${note}</span>` : ""}</td>
      <td><code style="font-size:11.5px">${a.key_label}</code></td>
      <td>${renderChordHtml(chord)}</td>
      <td class="lt-mode">${modeTxt(a.mode)}</td>
    </tr>`;
  }).join("");
  const cnt = document.getElementById("layoutCount");
  if(cnt) cnt.textContent = rows.length + " 项";
}

function renderSwipeSelects(){
  const opts = [`<option value="">不触发</option>`].concat(
    actionsCatalog.map(a => `<option value="${a.id}">${a.name} (${a.key_label})</option>`)
  ).join("");
  document.querySelectorAll("[data-swipe]").forEach(sel => {
    const dir = sel.dataset.swipe;
    if(sel.innerHTML !== opts) sel.innerHTML = opts;
    sel.value = touchpadSwipes[dir] || "";
    sel.onchange = async () => {
      touchpadSwipes[dir] = sel.value;
      syncTouchpadVisuals();
      await workbenchApi.post("/api/bindings", {touchpad_swipes: {[dir]: sel.value}});
    };
  });
}

function syncTouchpadVisuals(){
  const isMouse = touchpadState.mode === "mouse";
  const btn = document.getElementById("tpModeBtn");
  btn.textContent = isMouse ? "触控板：鼠标模式（左/右轻点）" : "触控板：快捷手势模式";
  btn.classList.toggle("mouse-mode", isMouse);
  document.getElementById("tpModeLabel").textContent = isMouse ? "鼠标模式" : "手势模式";

  const mg = document.getElementById("tpMouseGuides");
  const gg = document.getElementById("tpGestureGuides");
  if(mg && gg){
    mg.setAttribute("opacity", isMouse ? "1" : "0");
    gg.setAttribute("opacity", isMouse ? "0" : "0.72");
  }
  const shortLabel = id => {
    const map = {lomi_trace:"足迹", guidebook:"指南", stow_tool:"收起", show_mouse:"鼠标", close_ui:"关闭", tool_wheel:"工具环", use_tool:"工具", slow_walk:"慢走", starbay:"星湾"};
    if(map[id]) return map[id];
    const n = actionName(id);
    return n.length > 3 ? n.slice(0, 2) : n;
  };
  const hu = document.getElementById("tpHintUp");
  const hd = document.getElementById("tpHintDown");
  const hl = document.getElementById("tpHintLeft");
  const hr = document.getElementById("tpHintRight");
  if(hu) hu.textContent = "↑ " + shortLabel(touchpadSwipes.up);
  if(hd) hd.textContent = "↓ " + shortLabel(touchpadSwipes.down);
  if(hl) hl.textContent = "← " + shortLabel(touchpadSwipes.left);
  if(hr) hr.textContent = shortLabel(touchpadSwipes.right) + " →";
}

/* ---------- 自定义按键录制状态机（支持单键 + 任意双键组合） ---------- */
function startCapture(actionId, buildScope){
  const spec = actionsCatalog.find(a => a.id === actionId);
  if(!spec) return;
  capture.actionId = actionId;
  capture.scope = buildScope ? "build" : "normal";
  capture.draft = null;
  capture.firstBtn = null;
  capture.locked = false;
  capture.prevButtons = new Set(reading.pressed || []);
  capture.waitingClear = capture.prevButtons.size > 0;

  document.getElementById("captureBox").hidden = false;
  document.getElementById("captureTitle").textContent = `正在改键：${spec.name} (${spec.key_label})`;
  document.getElementById("captureHint").textContent = "请在手柄上按下触发键；按住修饰键再按第二键即可录组合键（也可点左侧手柄线稿按键）。";
  updateCaptureUI();
  renderActionLists();
  workbenchApi.post("/api/capture", {active: true});
}

function stopCapture(){
  capture.actionId = null;
  capture.draft = null;
  capture.firstBtn = null;
  capture.locked = false;
  document.getElementById("captureBox").hidden = true;
  renderActionLists();
  workbenchApi.post("/api/capture", {active: false});
}

function captureFromVirtualClick(btn){
  if(!capture.actionId) return;
  if(!capture.firstBtn || capture.locked){
    capture.firstBtn = btn;
    capture.draft = btn;
    capture.locked = false;
  } else if(btn !== capture.firstBtn){
    capture.draft = `${capture.firstBtn}+${btn}`;
    capture.locked = true;
  }
  updateCaptureUI();
}

function stepCaptureFromGamepad(pressedList){
  if(!capture.actionId) return;
  const ignored = new Set(["guide", "touchpad"]);
  const cur = new Set((pressedList || []).filter(b => !ignored.has(b)));

  if(capture.waitingClear){
    if(cur.size === 0) capture.waitingClear = false;
    capture.prevButtons = cur;
    return;
  }

  const newly = [...cur].filter(b => !capture.prevButtons.has(b));
  const released = [...capture.prevButtons].filter(b => !cur.has(b));

  if(newly.length){
    if(capture.locked || !capture.firstBtn){
      // 开启新一轮录制
      capture.firstBtn = newly[0];
      capture.draft = newly[0];
      capture.locked = false;
      if(newly.length >= 2){
        capture.draft = `${newly[0]}+${newly[1]}`;
        capture.locked = true;
      }
      updateCaptureUI();
    } else {
      // 按住第一键的同时按下第二键 -> 锁定组合键！
      const second = newly.find(b => b !== capture.firstBtn);
      if(second){
        capture.draft = `${capture.firstBtn}+${second}`;
        capture.locked = true;
        updateCaptureUI();
      }
    }
  }

  if(capture.firstBtn && released.includes(capture.firstBtn) && !capture.locked){
    // 松开第一键且未按第二键 -> 锁定单键！
    capture.draft = capture.firstBtn;
    capture.locked = true;
    updateCaptureUI();
  }

  capture.prevButtons = cur;
}

function updateCaptureUI(){
  const chordEl = document.getElementById("captureChord");
  const saveBtn = document.getElementById("captureSave");
  const confEl = document.getElementById("captureConflict");

  if(capture.draft === null){
    chordEl.innerHTML = `<span style="color:var(--ink-3);font-weight:500">等待在手柄上按键…</span>`;
    saveBtn.disabled = true;
    confEl.hidden = true;
    return;
  }

  chordEl.innerHTML = renderChordHtml(capture.draft);
  saveBtn.disabled = false;

  if(capture.draft){
    // 自由叠加（搭积木）：同键的其他功能不会被替换，保存后一起触发。
    const compareTable = capture.scope === "build" ? effectiveBuildBindings() : bindings;
    const sharers = actionsCatalog.filter(a => a.id !== capture.actionId && compareTable[a.id] === capture.draft);
    if(sharers.length){
      const names = sharers.map(a => a.name).join("、");
      confEl.textContent = `该键已分配给「${names}」，保存后将与它们叠加共用（不会替换，可随时重录）。`;
      confEl.hidden = false;
    } else {
      confEl.hidden = true;
    }
  } else {
    confEl.hidden = true;
  }
}

async function saveCapture(){
  if(!capture.actionId || capture.draft === null) return;
  const actId = capture.actionId;
  const newChord = capture.draft;
  const isBuild = capture.scope === "build";
  const prevBindings = {...bindings};
  const prevBuild = {...buildOverrides};
  const confEl = document.getElementById("captureConflict");
  const payload = isBuild
    ? {build_overrides: {[actId]: newChord}}
    : {bindings: {[actId]: newChord}};
  const res = await workbenchApi.post("/api/bindings", payload);
  if(res && res.ok === false){
    bindings = res.bindings || prevBindings;
    buildOverrides = res.build_overrides || prevBuild;
    if(confEl){
      confEl.textContent = res.error || "该组合键与当前按键冲突，无法保存。";
      confEl.hidden = false;
    }
    renderActionLists();
    return;
  }
  if(res && res.bindings) bindings = res.bindings;
  if(res && res.build_overrides) buildOverrides = res.build_overrides;
  if(!res || (!res.bindings && !res.build_overrides)){
    // 自由叠加：仅更新被重录的功能，同键的其他功能保持不动。
    if(isBuild) buildOverrides[actId] = newChord;
    else bindings[actId] = newChord;
  }
  stopCapture();
  document.getElementById("livePillText").textContent =
    `已保存「${actionName(actId)}」${isBuild ? "建造" : ""}键位`;
}

async function toggleTouchpadMode(){
  const next = touchpadState.mode === "mouse" ? "gesture" : "mouse";
  touchpadState.mode = next;
  syncTouchpadVisuals();
  await workbenchApi.post("/api/touchpad/mode", {mode: next});
}

function labelForAct(act){
  const m = MODELS[currentKind];
  return m.labels[act] || act.toUpperCase();
}

function applyInput(){
  if(!padEls.acts) return;
  const pressed = new Set([...(reading.pressed || []), ...manualPressed]);

  for(const el of padEls.acts){
    el.classList.toggle("on", pressed.has(el.dataset.act));
  }

  // DualSense 触控板实时手指红/蓝点追踪
  const tpDot = document.getElementById("tpFinger");
  const t = reading.touch || {};
  if(tpDot){
    if(t.active){
      const sx = 316 + (t.x || 0) * 128;
      const sy = 98 + (t.y || 0) * 90;
      tpDot.setAttribute("cx", sx.toFixed(1));
      tpDot.setAttribute("cy", sy.toFixed(1));
      tpDot.setAttribute("opacity", "1");
    } else {
      tpDot.setAttribute("opacity", "0");
    }
  }

  const pill = document.getElementById("livePill");
  const pillText = document.getElementById("livePillText");
  if(capture.actionId){
    pill.classList.add("active-input");
    pillText.textContent = `改键录制中 · ${actionName(capture.actionId)}`;
  } else if(pressed.size){
    const labels = [...pressed].slice(0, 4).map(labelForAct);
    const actHit = [...activeActions].map(actionName);
    pillText.textContent = actHit.length ? `${labels.join(" + ")} → ${actHit[0]}` : labels.join(" · ");
    pill.classList.add("active-input");
  } else {
    pill.classList.remove("active-input");
    const dev = lastState && lastState.device;
    if(dev){
      const bat = typeof dev.battery === "number" ? ` · 电量 ${dev.battery}%` : "";
      const modeTxt = lastState && lastState.mouse_mode
        ? " · 鼠标模式"
        : (currentKind === "playstation" ? ` · 触控板${touchpadState.mode === "mouse" ? "鼠标" : "手势"}` : "");
      pillText.textContent = `${transportLabel(dev.transport)}${modeTxt}${bat}`;
    } else {
      pillText.textContent = "右侧点选任意功能即可手柄改键";
    }
  }

  const [lx, ly] = reading.left_stick || [0, 0];
  const [rx, ry] = reading.right_stick || [0, 0];
  for(const cap of padEls.caps){
    const isLeft = cap.closest("[data-stick]").dataset.stick === "left";
    const x = isLeft ? lx : rx, y = isLeft ? ly : ry;
    cap.style.transform = `translate(${x * 6}px, ${-y * 6}px)`;
  }
  for(const s of padEls.sticks){
    const isLeft = s.dataset.stick === "left";
    const active = isLeft ? (pressed.has("l3") || Math.hypot(lx, ly) > config.deadzone_left)
                          : (pressed.has("r3") || Math.hypot(rx, ry) > config.deadzone_right);
    s.classList.toggle("on", active);
  }

  let [lt, rt] = reading.triggers || [0, 0];
  if(manualPressed.has("l2")) lt = Math.max(lt, 1);
  if(manualPressed.has("r2")) rt = Math.max(rt, 1);

  document.getElementById("ltBar").style.transform = `scaleX(${lt})`;
  document.getElementById("rtBar").style.transform = `scaleX(${rt})`;
  document.getElementById("ltVal").textContent = Math.round(lt * 100) + "%";
  document.getElementById("rtVal").textContent = Math.round(rt * 100) + "%";
  document.getElementById("miniLt").textContent = Math.round(lt * 100) + "%";
  document.getElementById("miniRt").textContent = Math.round(rt * 100) + "%";
  document.getElementById("miniL").textContent = `${lx.toFixed(1)},${ly.toFixed(1)}`;
  document.getElementById("miniR").textContent = `${rx.toFixed(1)},${ry.toFixed(1)}`;

  const dxL = lx * 34, dyL = -ly * 34;
  const dxR = rx * 34, dyR = -ry * 34;
  document.getElementById("puckL").setAttribute("transform", `translate(${dxL.toFixed(1)} ${dyL.toFixed(1)})`);
  document.getElementById("puckR").setAttribute("transform", `translate(${dxR.toFixed(1)} ${dyR.toFixed(1)})`);
  document.getElementById("viewL").classList.toggle("active", Math.hypot(lx, ly) > config.deadzone_left || pressed.has("l3"));
  document.getElementById("viewR").classList.toggle("active", Math.hypot(rx, ry) > config.deadzone_right || pressed.has("r3"));
  document.getElementById("vecL").setAttribute("x2", (50 + dxL).toFixed(1));
  document.getElementById("vecL").setAttribute("y2", (50 + dyL).toFixed(1));
  document.getElementById("vecR").setAttribute("x2", (50 + dxR).toFixed(1));
  document.getElementById("vecR").setAttribute("y2", (50 + dyR).toFixed(1));
  document.getElementById("valL").textContent = `${lx >= 0 ? "+" : ""}${lx.toFixed(2)}, ${ly >= 0 ? "+" : ""}${ly.toFixed(2)}`;
  document.getElementById("valR").textContent = `${rx >= 0 ? "+" : ""}${rx.toFixed(2)}, ${ry >= 0 ? "+" : ""}${ry.toFixed(2)}`;
}

function transportLabel(t){
  const map = {
    "hid-usb": "原生 HID · USB", "hid-bt": "原生 HID · 蓝牙", "hid": "原生 HID 直连",
    "xinput": "原生 XInput", "winmm": "DirectInput", "web": "Web Gamepad API",
    "android-usb": "Android OTG/USB", "android-bt": "Android 蓝牙手柄", "android": "Android 原生手柄"
  };
  return map[(t || "").toLowerCase()] || "原生适配";
}

function syncConfigUI(cfg){
  if(!cfg) return;
  config = {...config, ...cfg};
  const dzL = document.getElementById("cfgDzL");
  const sens = document.getElementById("cfgSens");
  const lookCurve = document.getElementById("cfgLookCurve");
  const lookSmooth = document.getElementById("cfgLookSmooth");
  const mouseSens = document.getElementById("cfgMouseSens");
  const ctxRight = document.getElementById("cfgCtxRight");
  const ctxTop = document.getElementById("cfgCtxTop");
  const tpSens = document.getElementById("cfgTpSens");
  const trig = document.getElementById("cfgTrig");
  const trigRel = document.getElementById("cfgTrigRel");
  const trigHold = document.getElementById("cfgTrigHold");
  if(document.activeElement !== dzL) dzL.value = config.deadzone_left;
  if(document.activeElement !== sens) sens.value = config.look_sensitivity;
  if(lookCurve && document.activeElement !== lookCurve) lookCurve.value = config.look_curve ?? 1.8;
  if(lookSmooth && document.activeElement !== lookSmooth) lookSmooth.value = config.look_smoothing ?? 0.35;
  if(mouseSens && document.activeElement !== mouseSens) mouseSens.value = config.mouse_mode_sensitivity ?? 0.75;
  if(ctxRight && document.activeElement !== ctxRight) ctxRight.value = config.context_button_right_h ?? 0.6048;
  if(ctxTop && document.activeElement !== ctxTop) ctxTop.value = config.context_button_top_h ?? 0.035;
  if(document.activeElement !== tpSens) tpSens.value = config.touchpad_sensitivity;
  if(document.activeElement !== trig) trig.value = config.trigger_threshold;
  if(trigRel && document.activeElement !== trigRel) trigRel.value = config.trigger_release;
  if(trigHold && document.activeElement !== trigHold) trigHold.value = config.trigger_min_hold;
  document.getElementById("cfgDzLVal").textContent = Math.round(config.deadzone_left * 100) + "%";
  document.getElementById("cfgSensVal").textContent = Number(config.look_sensitivity).toFixed(2) + "×";
  if(document.getElementById("cfgLookCurveVal")) document.getElementById("cfgLookCurveVal").textContent = Number(config.look_curve ?? 1.8).toFixed(2);
  if(document.getElementById("cfgLookSmoothVal")) document.getElementById("cfgLookSmoothVal").textContent = Math.round((config.look_smoothing ?? 0.35) * 100) + "%";
  if(document.getElementById("cfgMouseSensVal")) document.getElementById("cfgMouseSensVal").textContent = Number(config.mouse_mode_sensitivity ?? 0.75).toFixed(2) + "×";
  if(document.getElementById("cfgCtxRightVal")) document.getElementById("cfgCtxRightVal").textContent = Number(config.context_button_right_h ?? 0.6048).toFixed(3);
  if(document.getElementById("cfgCtxTopVal")) document.getElementById("cfgCtxTopVal").textContent = Number(config.context_button_top_h ?? 0.035).toFixed(3);
  document.getElementById("cfgTpSensVal").textContent = Number(config.touchpad_sensitivity).toFixed(2) + "×";
  document.getElementById("cfgTrigVal").textContent = Math.round(config.trigger_threshold * 100) + "%";
  if(document.getElementById("cfgTrigRelVal")) document.getElementById("cfgTrigRelVal").textContent = Math.round(config.trigger_release * 100) + "%";
  if(document.getElementById("cfgTrigHoldVal")) document.getElementById("cfgTrigHoldVal").textContent = Number(config.trigger_min_hold).toFixed(2) + "s";
  document.getElementById("cfgInvertY").checked = !!config.invert_y;
  document.getElementById("cfgSwitchA").checked = !!config.nintendo_confirm_east;
  document.getElementById("cfgAutoAlt").checked = !!config.auto_alt_mouse_mode;
  document.getElementById("cfgSuppressClick").checked = config.suppress_click_while_tool !== false;
  document.getElementById("cfgMenuNavigation").checked = !workbenchApi.isAndroid && menuNavAvailable && !!config.menu_navigation;
  document.getElementById("cfgMenuNavigation").disabled = workbenchApi.isAndroid || !menuNavAvailable;
  const menuNavHint = document.getElementById("cfgMenuNavHint");
  if(menuNavHint) menuNavHint.style.display = menuNavAvailable ? "none" : "block";
  document.getElementById("cfgAnyWin").checked = !!config.target_any_window;
  const hudSection = document.getElementById("hudSection");
  if(hudSection){
    hudSection.style.display = workbenchApi.isAndroid ? "none" : "";
    const hudEnabled = document.getElementById("cfgHudEnabled");
    const hudOpacity = document.getElementById("cfgHudOpacity");
    const hudOpacityVal = document.getElementById("cfgHudOpacityVal");
    const hudHint = document.getElementById("cfgHudHint");
    if(hudEnabled){
      hudEnabled.checked = hudAvailable && config.hud_enabled !== false;
      hudEnabled.disabled = !hudAvailable;
    }
    if(hudOpacity){
      if(document.activeElement !== hudOpacity) hudOpacity.value = config.hud_opacity ?? 1;
      hudOpacity.disabled = !hudAvailable;
    }
    if(hudOpacityVal) hudOpacityVal.textContent = Math.round(Number(config.hud_opacity ?? 1) * 100) + "%";
    if(hudHint) hudHint.style.display = hudAvailable ? "none" : "block";
  }
  const dzLPct = Math.max(14, Math.round(config.deadzone_left * 68)) + "%";
  const dzRPct = Math.max(14, Math.round(config.deadzone_right * 68)) + "%";
  document.getElementById("dzCircleL").style.width = dzLPct;
  document.getElementById("dzCircleL").style.height = dzLPct;
  document.getElementById("dzCircleR").style.width = dzRPct;
  document.getElementById("dzCircleR").style.height = dzRPct;
  const tg = document.getElementById("trigGrid");
  if(tg) tg.style.setProperty("--trig-mark", Math.round(config.trigger_threshold * 100) + "%");
}

function renderDeviceList(devices, activeId){
  const box = document.getElementById("deviceList");
  document.getElementById("devCount").textContent = devices.length + " 台";
  if(!devices.length){
    box.innerHTML = `<div class="proto-row"><span>暂未检测到在线实体手柄</span><code>等待插入</code></div>`;
    return;
  }
  box.innerHTML = devices.map(d => {
    const isActive = d.id === activeId;
    const bat = typeof d.battery === "number" ? ` · ${d.battery}%` : "";
    const domTag = d.domestic ? " · 国产(Xbox)" : "";
    const noFrames = d.data_ok === false;
    const idleSlot = !noFrames && d.transport === "xinput" && !d.activity;
    let stateTag = noFrames ? " · 无数据帧" : (d.last_report_id ? ` · ${d.last_report_id}` : (d.frames ? ` · ${d.frames} 帧` : ""));
    if(idleSlot) stateTag += " · 槽位无变化";
    const modeTag = d.report_mode === "bt-simple" ? " · 蓝牙简化报告"
                  : d.report_mode === "bt-full" ? " · 蓝牙完整报告"
                  : d.report_mode === "usb-full" ? " · USB 完整报告" : "";
    if(modeTag) stateTag += modeTag;
    const meta = `${transportLabel(d.transport)}${d.usb_id ? " · " + d.usb_id : ""}${domTag}${bat}${stateTag}`;
    const dotCls = (noFrames || idleSlot) ? "pause" : (isActive ? "on" : "");
    return `<button type="button" class="dev-item${isActive ? " active" : ""}" data-dev-id="${d.id}">
      <span class="dev-ico">${segIcon(normalizeKind(d.kind))}</span>
      <span class="dev-meta"><strong>${d.name}</strong><span>${meta}</span></span>
      <span class="dot ${dotCls}"></span>
    </button>`;
  }).join("");
  box.querySelectorAll("[data-dev-id]").forEach(btn => {
    btn.onclick = () => selectDevice(btn.dataset.devId);
  });
}

function zeroFrameHint(device, state){
  const usb = device.usb_id || "";
  const rid = state.last_report_id || "";
  if(/^057E:20/i.test(usb) && usb.toUpperCase() !== "057E:2009"){
    return "Switch 2 Pro 使用私有协议，Windows 原生 HID 读不到输入。请通过 Steam（启用 Switch Pro 支持）或厂商驱动接入，或在左侧切换到 XInput / DirectInput 通道。";
  }
  if((device.transport || "").indexOf("hid") === 0){
    const unsup = device.hid_unsupported || "";
    const hs = device.hid_handshake || "";
    const attempts = Number(device.hid_read_attempts || 0);
    const timeouts = Number(device.hid_read_timeouts || 0);
    if(unsup){
      return `已收到 HID 报文，但格式不被解析（${unsup}）。常见于第三方/仿制手柄使用非标准报告 ID，或固件在私有协议模式；请改用 USB 线连接或厂商驱动。`;
    }
    if(hs && /fail/.test(hs)){
      return `Switch 握手命令写入失败（${hs}），设备可能停在非标准报告模式而不发数据。请改用 USB 线连接、关闭 Steam Input / reWASD 后重新扫描。`;
    }
    if(attempts > 0 && timeouts >= attempts){
      return `HID 句柄已打开，但 ${attempts} 次读帧全部超时/零字节：设备一帧都没发。优先检查是否被 Steam Input / reWASD 独占或隐藏、是否选到了不产生数据的 HID 接口（当前接口 ${device.hid_usage || "未知"}），或改用 USB 线连接。`;
    }
    return `原生 HID 句柄已打开，但报文没有被解析${rid ? `（最近报文 ID ${rid}）` : ""}。常见于蓝牙 Switch Pro 或句柄被 Steam 独占：改用 USB 线连接、关闭 Steam 的控制器支持后重新扫描，或在左侧切换到其它通道。`;
  }
  return "设备在线但没有输入数据。请在左侧设备列表切换另一台设备，或关闭 Steam Input / reWASD 等虚拟手柄工具后重新扫描。";
}

function setTag(mode){
  const tag = document.getElementById("tag");
  const text = document.getElementById("tagText");
  tag.classList.toggle("live-mode", mode === "live");
  text.textContent = mode === "live" ? "自动识别" : mode === "preview" ? "预览模式" : "等待手柄";
}

function applyState(state){
  if(!state) return;
  lastState = state;
  const wu = document.getElementById("wheelUpCount"); if(wu) wu.textContent = String(state.wheel_up_sent ?? 0);
  const wd = document.getElementById("wheelDownCount"); if(wd) wd.textContent = String(state.wheel_down_sent ?? 0);
  const device = state.device;
  const devices = state.devices || (device ? [device] : []);
  reading = state.reading || reading;
  enabled = state.enabled !== false;
  if(typeof state.menu_nav_available === "boolean") menuNavAvailable = state.menu_nav_available;
  if(typeof state.hud_available === "boolean") hudAvailable = state.hud_available;
  if(state.config) syncConfigUI(state.config);
  if(Array.isArray(state.actions) && state.actions.length) actionsCatalog = state.actions;

  // 若不在录制中，同步服务端最新键位表
  let bindingsChanged = false;
  if(state.bindings && Object.keys(state.bindings).length){
    const prev = JSON.stringify(bindings);
    const next = JSON.stringify(state.bindings);
    if(prev !== next){ bindings = {...state.bindings}; bindingsChanged = true; }
  }
  if(state.build_overrides && Object.keys(state.build_overrides).length){
    const prev = JSON.stringify(buildOverrides);
    const next = JSON.stringify(state.build_overrides);
    if(prev !== next){ buildOverrides = {...state.build_overrides}; bindingsChanged = true; }
  }
  if(typeof state.build_mode === "boolean"){
    if(state.build_mode !== buildMode){ buildMode = state.build_mode; bindingsChanged = true; }
  }
  if(typeof state.build_tool_group === "number"){
    if(state.build_tool_group !== buildToolGroup){ buildToolGroup = state.build_tool_group; bindingsChanged = true; }
  }
  if(state.touchpad_swipes && Object.keys(state.touchpad_swipes).length){
    touchpadSwipes = {...touchpadSwipes, ...state.touchpad_swipes};
  }
  if(state.touchpad){
    touchpadState = {...touchpadState, ...state.touchpad};
  }

  const nextActive = new Set(state.active_actions || []);
  const activeChanged = JSON.stringify([...activeActions]) !== JSON.stringify([...nextActive]);
  activeActions = nextActive;

  // 后端录键超时或外部取消时，界面必须同步退出录制态，不能继续显示"正在改键"。
  if(state.capture_active === false && capture.actionId){
    capture.actionId = null;
    capture.draft = null;
    capture.firstBtn = null;
    capture.locked = false;
    document.getElementById("captureBox").hidden = true;
  }

  // 录制模式下把实体手柄按键（含 XInput 模拟扳机 LT/RT）送给录制状态机
  if(capture.actionId){
    const capPressed = new Set(reading.pressed || []);
    if((reading.left_trigger || 0) >= 0.45) capPressed.add("l2");
    if((reading.right_trigger || 0) >= 0.45) capPressed.add("r2");
    stepCaptureFromGamepad([...capPressed]);
  }

  const newId = device ? device.id : "";
  if(newId && newId !== lastConnectedId) follow = true;
  lastConnectedId = newId;

  if(device && follow){
    const kind = normalizeKind(device.kind);
    if(kind !== currentKind){ drawPad(kind, true); renderSeg(); }
    else { syncStaticLabels(MODELS[currentKind], device); }
    setTag("live");
  } else if(!device){
    syncStaticLabels(MODELS[currentKind], null);
    setTag(follow ? "idle" : "preview");
  } else {
    syncStaticLabels(MODELS[currentKind], null);
    setTag("preview");
  }

  if(bindingsChanged || activeChanged){
    renderActionLists();
  }
  syncTouchpadVisuals();

  const profileStatus = document.getElementById("profileStatus");
  const profileStatusText = document.getElementById("profileStatusText");
  const plateDot = document.getElementById("plateDot");
  const plateProto = document.getElementById("plateProto");
  const statusCard = document.getElementById("statusCard");
  const cardHeading = document.getElementById("cardHeading");
  const cardCopy = document.getElementById("cardCopy");
  const quickText = document.getElementById("quickActionText");
  const quickHint = document.getElementById("quickActionHint");
  const uipiBlocked = !!state.uipi_blocked;
  const needAndroidA11y = !!(workbenchApi.isAndroid && state.android_a11y === false);
  statusCard.classList.toggle("warn-card", uipiBlocked || needAndroidA11y);

  if(device){
    const bat = typeof device.battery === "number" ? ` · ${device.battery}%` : "";
    profileStatus.classList.toggle("connected", enabled);
    profileStatusText.textContent = (enabled ? "已连接" : "已暂停") + " · " + transportLabel(device.transport) + bat;
    plateDot.className = "dot " + (enabled ? "on" : "pause");
    plateProto.textContent = transportLabel(device.transport) + (device.usb_id ? " · " + device.usb_id : "");

    if(needAndroidA11y){
      cardHeading.textContent = `已识别 ${device.name} · 需开启无障碍手势服务`;
      cardCopy.textContent = "Android 端免 Root 映射手柄到屏幕触控需要启用系统无障碍服务（PetitPad 手柄映射）。点击下方按钮前往系统设置一键开启。";
      quickText.textContent = "打开 Android 无障碍设置并开启 PetitPad";
      quickHint.textContent = "免 Root 触控映射";
    } else if(uipiBlocked){
      cardHeading.textContent = "需要管理员权限才能控制《星布谷地》";
      cardCopy.textContent = "检测到 PetitPlanet.exe 以管理员权限运行，Windows UIPI 会拦截普通权限键鼠输入。请关闭后双击「启动PetitPad(管理员).bat」启动。";
      quickText.textContent = "发送一次原生震动脉冲（验证手柄连接）";
      quickHint.textContent = "UIPI 权限拦截中";
    } else {
      cardHeading.textContent = `已自动识别 · ${device.name}`;
      if(currentKind === "playstation"){
        cardCopy.textContent = touchpadState.mode === "mouse"
          ? "DualSense 触控板处于「鼠标模式」：单指/右摇杆移光标，按 × 键或轻点左半=左键确认，短按 ○ 发 Esc 返回，再按触控板或 R3 退出。"
          : "DualSense 触控板当前处于「快捷手势模式」：上滑地图 / 下滑相机 / 左滑络米足迹 / 右滑备忘录，按下触控板即可切入鼠标模式并自动显现光标。";
      } else if(lastState && lastState.mouse_mode){
        cardCopy.textContent = "当前为全局鼠标模式：右摇杆移光标，按 A/× 左键确认，短按 B/○ 发 Esc 返回，按 L1/LB 右键；再按一次鼠标模式键或开始打字自动退出。";
      } else {
        const modLbl = MODELS[currentKind].labels.l1;
        cardCopy.textContent = device.domestic
          ? `已识别为国产手柄并归入 Xbox 布局。按住 ${modLbl} + 十字键/Y 触发菜单组合键；点右侧任意功能可直接自定义改键并保存。`
          : `已自动装载《星布谷地》全部 30 项操作（含 ${modLbl} 组合键层）。点击右侧任意功能可直接录制自定义单键或组合键。`;
      }
      quickText.textContent = "发送一次原生震动脉冲测试";
      quickHint.textContent = transportLabel(device.transport);
    }
  } else {
    profileStatus.classList.remove("connected");
    profileStatusText.textContent = enabled ? "未连接 · 预览中" : "已暂停";
    plateDot.className = "dot " + (enabled ? "sky" : "pause");
    plateProto.textContent = "预览模式";
    cardHeading.textContent = "自动分配《星布谷地》全部 30 项操作";
    cardCopy.textContent = "右侧点选任意功能即可在手柄上按单键或组合键（如按住 L1/LB + 十字键）重新绑定并保存；DualSense 触控板支持四向快捷手势，按下切换分半鼠标模式时自动显现游戏光标。";
    quickText.textContent = "立即重新扫描原生 HID / XInput 手柄";
    quickHint.textContent = "支持 USB 与蓝牙直连";
  }

  document.getElementById("focusState").textContent = state.foreground ? "游戏中" : (state.game_running ? "后台 · 映射暂停" : "未启动");
  const diagGame = document.getElementById("diagGame");
  diagGame.textContent = state.foreground ? "前台中" : (state.game_running ? "已运行(后台)" : "未检测到");
  diagGame.className = state.foreground ? "ok" : "";
  diagGame.title = `前台进程: ${state.fg_exe || "未知"} | 标题: ${state.fg_title || "未知"} | 窗口类: ${state.fg_class || "未知"}`;
  const diagFrames = document.getElementById("diagFrames");
  if(diagFrames){
    if(!device){
      diagFrames.textContent = "等待设备"; diagFrames.className = "";
    } else if(state.data_ok === false){
      diagFrames.textContent = "0 帧 · 无输入"; diagFrames.className = "warn";
    } else if(device.transport === "xinput" || device.transport === "winmm"){
      diagFrames.textContent = state.activity ? `槽位活跃 · ${state.activity} 次变化` : "槽位在线 · 等待输入";
      diagFrames.className = state.activity ? "ok" : "";
    } else {
      diagFrames.textContent = `${state.frames || 0} 帧${state.last_report_id ? " · " + state.last_report_id : ""}`;
      diagFrames.className = "ok";
    }
  }
  const diagMode = document.getElementById("diagReportMode");
  if(diagMode){
    const m = state.report_mode || (device && device.report_mode) || "";
    const modeLabels = {"usb-full":"USB 完整 (0x01)", "bt-full":"蓝牙完整 (0x31)", "bt-simple":"蓝牙简化 (0x01)"};
    if(!device){ diagMode.textContent = "—"; diagMode.className = ""; }
    else if(m === "bt-simple"){ diagMode.textContent = "蓝牙简化 · 已尝试恢复"; diagMode.className = "warn"; }
    else if(m){ diagMode.textContent = modeLabels[m] || m; diagMode.className = "ok"; }
    else { diagMode.textContent = "未识别"; diagMode.className = ""; }
  }
  const dHidRead = document.getElementById("diagHidRead");
  if(dHidRead){
    if(!device || !device.native_hid){ dHidRead.textContent = "—"; dHidRead.className = ""; }
    else {
      const attempts = Number(device.hid_read_attempts || 0);
      const timeouts = Number(device.hid_read_timeouts || 0);
      dHidRead.textContent = `${attempts} 次 / ${timeouts} 次`;
      dHidRead.className = attempts && timeouts >= attempts ? "warn" : (attempts ? "ok" : "");
    }
  }
  const dHidUnsup = document.getElementById("diagHidUnsupported");
  if(dHidUnsup){
    const v = device && device.hid_unsupported ? device.hid_unsupported : "";
    dHidUnsup.textContent = v || (device && device.native_hid ? "无" : "—");
    dHidUnsup.className = v ? "warn" : "";
  }
  const dHidHand = document.getElementById("diagHidHandshake");
  if(dHidHand){
    const v = device && device.hid_handshake ? device.hid_handshake : "";
    dHidHand.textContent = v || (device && device.native_hid ? "未执行" : "—");
    dHidHand.className = v && /fail/.test(v) ? "warn" : (v ? "ok" : "");
  }
  const dHidUsage = document.getElementById("diagHidUsage");
  if(dHidUsage){
    dHidUsage.textContent = (device && device.hid_usage) || "—";
    dHidUsage.className = "";
  }
  const diagBuild = document.getElementById("diagBuild");
  if(diagBuild) diagBuild.textContent = state.build_id || "—";
  const diagAdmin = document.getElementById("diagAdmin");
  diagAdmin.textContent = state.is_admin ? "管理员模式" : "普通权限";
  diagAdmin.className = state.is_admin ? "ok" : (state.game_elevated ? "warn" : "");
  const diagSend = document.getElementById("diagSend");
  if(uipiBlocked){ diagSend.textContent = "被 UIPI 拦截"; diagSend.className = "warn"; }
  else if(config.target_any_window){ diagSend.textContent = "全窗口测试中"; diagSend.className = "ok"; }
  else { diagSend.textContent = state.foreground ? "正常送达" : "已暂停 · 等待游戏焦点"; diagSend.className = state.foreground ? "ok" : "warn"; }

  const focusWarn = document.getElementById("focusWarn");
  if(focusWarn){
    const anyWin = !!(state.config && state.config.target_any_window);
    const noticeFresh = !!(state.notice && (Date.now() / 1000 - (state.notice_at || 0)) < 8);
    let title = "", text = "";
    if(location.hash === "#old-build"){
      title = "后台仍在运行旧版本 PetitPad";
      text = "检测到本地服务不是当前版本：为避免两个实例抢同一手柄，界面已复用旧服务。请在任务管理器结束所有 PetitPad 进程后重新启动，否则修复不会生效。";
    } else if(location.hash === "#port-conflict"){
      title = "端口被占用，已自动改用其它端口";
      text = "8765 被其它程序或残留的 PetitPad 占用，本界面现使用端口 " + (location.port || "8765") +
             "。建议在任务管理器结束旧的 PetitPad 进程，避免两个实例同时读取手柄。";
    } else if(noticeFresh){
      title = "已自动切换手柄通道";
      text = state.notice;
    } else if(!enabled){
      // F8 暂停已有明显指示，不重复提示
    } else if(device && (state.report_mode || device.report_mode) === "bt-simple"){
      title = "蓝牙 DualSense 回落到简化报告";
      text = "手柄从完整的 0x31 报文回落到 0x01 简化报文：旧版会把按钮字节读错，表现就是「玩一会儿只剩左摇杆还能动」。本版已能正确解析简化报文，并会自动请求恢复完整模式、定期发送零强度保活包（不产生任何震动）。若按键仍不灵，请改用 USB 线连接，或在左侧设备列表点「重新扫描」。";
    } else if(device && state.data_ok === false){
      title = "手柄已识别，但没有读到任何输入帧";
      text = zeroFrameHint(device, state);
    } else if(!anyWin && !state.game_running){
      title = "等待《星布谷地》启动";
      text = "尚未检测到游戏窗口，手柄输入暂不发送。启动游戏后点回游戏窗口即可继续。";
    } else if(!anyWin && !state.foreground){
      title = "映射已暂停：游戏窗口不在前台";
      text = "输入只会发给当前前台窗口。点回《星布谷地》游戏窗口即可继续；把控制面板留在前台时，左摇杆和按键都不会生效——这是系统输入机制限制，不是手柄断连。";
    }
    focusWarn.hidden = !text;
    if(text){
      document.getElementById("focusWarnTitle").textContent = title;
      document.getElementById("focusWarnText").textContent = text;
    }
  }

  document.getElementById("power").setAttribute("aria-pressed", String(enabled));
  document.getElementById("power").classList.toggle("paused", !enabled);
  document.getElementById("powerDot").className = "dot " + (enabled ? "on" : "pause");
  document.getElementById("powerText").textContent = enabled ? "已启用" : "已暂停";

  if(workbenchApi.isAndroid){
    const androidWarn = document.getElementById("focusWarn");
    if(androidWarn) androidWarn.hidden = true;
    document.getElementById("stampText").textContent = "PetitPad Android · 原生蓝牙/USB 手柄 + 触控映射 · 60 Hz";
    document.getElementById("focusState").textContent = state.android_a11y ? "服务运行中" : "待开启服务";
    diagGame.textContent = state.android_a11y ? "跨应用监听中" : "待开启无障碍";
    diagGame.className = state.android_a11y ? "ok" : "warn";
    diagAdmin.textContent = "免 Root 权限";
    diagAdmin.className = "ok";
    diagSend.textContent = state.android_a11y ? "触控手势就绪" : "待开启无障碍";
    diagSend.className = state.android_a11y ? "ok" : "warn";
    if(needAndroidA11y && !device){
      cardHeading.textContent = "开启 Android 无障碍服务以映射到《星布谷地》";
      cardCopy.textContent = "连接蓝牙/OTG 手柄（Xbox、DualSense、Switch Pro 及国产手柄）即自动识别；开启系统无障碍服务后可将摇杆与组合键免 Root 映射为屏幕触控。";
      quickText.textContent = "打开 Android 无障碍设置并开启 PetitPad";
      quickHint.textContent = "免 Root 触控映射";
    }
  }
  renderDeviceList(devices, device ? device.id : "");
  applyInput();
}

/* ============================================================
   界面导航、布局切换与 API 交互
   ============================================================ */
const TAB_ORDER = ["bindings", "telemetry", "devices", "layout"];
function switchTab(tab){
  const idx = Math.max(0, TAB_ORDER.indexOf(tab));
  document.getElementById("shell").classList.remove("inspector-closed");
  document.querySelectorAll(".insp-tab").forEach(btn => {
    const on = btn.dataset.tab === tab;
    btn.classList.toggle("active", on);
    btn.setAttribute("aria-selected", String(on));
  });
  const slider = document.getElementById("inspTabsSlider");
  if(slider) slider.style.transform = `translateX(${idx * 100}%)`;
  document.querySelectorAll(".tab-pane").forEach(p => {
    p.classList.toggle("active", p.id === "pane-" + tab);
  });
  document.querySelectorAll("[data-rail]").forEach(btn => {
    btn.classList.toggle("active", btn.dataset.rail === tab);
  });
}

function renderSeg(){
  const seg = document.getElementById("seg");
  if(!seg.querySelector(".seg-indicator")){
    seg.innerHTML = `<span class="seg-indicator" id="segIndicator" aria-hidden="true"></span>` + MODEL_ORDER.map(kind => {
      const m = MODELS[kind];
      return `<button type="button" role="tab" aria-selected="false" data-kind="${kind}">
        <span class="lg">${segIcon(kind)}</span><span>${m.seg}</span></button>`;
    }).join("");
    seg.querySelectorAll("button").forEach(btn => {
      btn.onclick = () => {
        follow = false;
        if(btn.dataset.kind !== currentKind) drawPad(btn.dataset.kind, true);
        else syncStaticLabels(MODELS[currentKind], null);
        renderSeg();
        setTag("preview");
      };
    });
  }
  const activeIdx = Math.max(0, MODEL_ORDER.indexOf(currentKind));
  const indicator = document.getElementById("segIndicator");
  if(indicator) indicator.style.transform = `translateX(${activeIdx * 100}%)`;
  seg.querySelectorAll("button").forEach(btn => {
    const active = btn.dataset.kind === currentKind;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });
}

function cycleModel(){
  follow = false;
  const next = MODEL_ORDER[(MODEL_ORDER.indexOf(currentKind) + 1) % MODEL_ORDER.length];
  drawPad(next, true);
  renderSeg();
  setTag("preview");
}

function segIcon(kind){
  const stroke = `fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round"`;
  if(kind === "playstation") return `<svg width="15" height="15" viewBox="0 0 16 16"><path d="M8 2.4 10.8 7.2H5.2Z" ${stroke}/><circle cx="8" cy="12" r="2" ${stroke}/></svg>`;
  if(kind === "switch") return `<svg width="15" height="15" viewBox="0 0 16 16"><rect x="1.8" y="3.6" width="5.2" height="8.8" rx="2.3" ${stroke}/><rect x="9" y="3.6" width="5.2" height="8.8" rx="2.3" ${stroke}/><circle cx="4.4" cy="6.8" r=".95" fill="currentColor"/><circle cx="11.6" cy="10.4" r=".95" fill="currentColor"/></svg>`;
  return `<svg width="15" height="15" viewBox="0 0 16 16"><circle cx="8" cy="8" r="6" ${stroke}/><path d="M4.6 4.6c1.7 1.5 5.1 5 6.8 6.8M11.4 4.6C9.7 6.1 6.3 9.6 4.6 11.4" ${stroke}/></svg>`;
}

window.__onAndroidState = function(payload){
  try{
    const data = typeof payload === "string" ? JSON.parse(payload) : payload;
    applyState(data);
  }catch(e){}
};

async function triggerRescan(){
  const hint = document.getElementById("quickActionHint");
  hint.textContent = "正在扫描…";
  const res = await workbenchApi.post("/api/rescan", {});
  if(res && res.devices){
    renderDeviceList(res.devices, lastState && lastState.device ? lastState.device.id : "");
    hint.textContent = res.devices.length ? `发现 ${res.devices.length} 台手柄` : "未检测到新设备";
  } else {
    pollWebGamepad();
    hint.textContent = "已检查浏览器与本地接口";
  }
}

async function triggerRumble(){
  const hint = document.getElementById("quickActionHint");
  const res = await workbenchApi.post("/api/rumble", {strength: 0.45, duration: 0.22});
  if(res){
    if(res.ok){ hint.textContent = "已触发震动"; return; }
    hint.textContent = res.error || (res.blocked ? "震动已被触觉设置禁止" : "请先连接支持震动的实体手柄");
    return;
  }
  // 仅在无本地后端（纯浏览器静态预览）时回退 Web Gamepad API，绝不绕过后端紧急停止状态
  const pads = navigator.getGamepads ? navigator.getGamepads() : [];
  const gp = [...pads].find(Boolean);
  if(gp && gp.vibrationActuator && gp.vibrationActuator.playEffect){
    try{
      await gp.vibrationActuator.playEffect("dual-rumble", {duration: 220, strongMagnitude: 0.45, weakMagnitude: 0.3});
      hint.textContent = "已触发震动";
      return;
    }catch(e){}
  }
  hint.textContent = "请先连接支持震动的实体手柄";
}

async function selectDevice(id){
  follow = true;
  await workbenchApi.post("/api/device", {id});
  if(workbenchApi.hasAndroidState){
    try{ applyState(await workbenchApi.getState()); }catch(e){}
  } else {
    poll();
  }
}

function classifyBrowserPad(id){
  const low = (id || "").toLowerCase();
  if(low.includes("054c") || low.includes("dualsense") || low.includes("dualshock") || low.includes("wireless controller")) return {kind:"playstation", vendor:"Sony", domestic:false};
  if(low.includes("057e") || low.includes("switch") || low.includes("pro controller") || low.includes("joy-con")) return {kind:"switch", vendor:"Nintendo", domestic:false};
  const domesticKeys = [["flydigi","飞智 Flydigi"],["direwolf","飞智 Flydigi"],["betop","北通 BETOP"],["gamesir","盖世小鸡 GameSir"],["8bitdo","八位堂 8BitDo"],["bigbig","墨将 BIGBIG WON"],["gulikit","谷粒 GuliKit"],["machenike","雷神 Machenike"]];
  for(const [k, brand] of domesticKeys){ if(low.includes(k)) return {kind:"xbox", vendor:brand, domestic:true}; }
  return {kind:"xbox", vendor:"Microsoft", domestic:false};
}

function pollWebGamepad(){
  if(demo || workbenchApi.isAndroid || (lastState && lastState.device && lastState.device.transport !== "web")) return;
  if(!navigator.getGamepads) return;
  const pads = [...navigator.getGamepads()].filter(Boolean);
  if(!pads.length) return;
  const gp = pads[0];
  const info = classifyBrowserPad(gp.id);
  const mapIdx = [[0,"south"],[1,"east"],[2,"west"],[3,"north"],[4,"l1"],[5,"r1"],[6,"l2"],[7,"r2"],[8,"back"],[9,"start"],[10,"l3"],[11,"r3"],[12,"dpad_up"],[13,"dpad_down"],[14,"dpad_left"],[15,"dpad_right"],[16,"guide"],[17,"touchpad"]];
  const pressed = [];
  for(const [idx, act] of mapIdx){ if(gp.buttons[idx] && gp.buttons[idx].pressed) pressed.push(act); }
  applyState({
    enabled, foreground:false, game_running:false, is_admin:false, uipi_blocked:false, config,
    device:{id:"web:0", index:0, kind:info.kind, name:gp.id.split("(")[0].trim() || MODELS[info.kind].name, vendor:info.vendor, domestic:info.domestic, transport:"web", usb_id:"", connected:true, battery:null},
    devices:[{id:"web:0", index:0, kind:info.kind, name:gp.id.split("(")[0].trim() || "Web 手柄", vendor:info.vendor, domestic:info.domestic, transport:"web", usb_id:"", connected:true}],
    reading:{connected:true, pressed, left_stick:[Number((gp.axes[0]||0).toFixed(3)), Number((-(gp.axes[1]||0)).toFixed(3))], right_stick:[Number((gp.axes[2]||0).toFixed(3)), Number((-(gp.axes[3]||0)).toFixed(3))], triggers:[Number((gp.buttons[6]?gp.buttons[6].value:0).toFixed(3)), Number((gp.buttons[7]?gp.buttons[7].value:0).toFixed(3))], touch:{active:false,x:0,y:0,click:pressed.includes("touchpad")}}
  });
}

let pollFails = 0;
function showServiceDown(){
  const warn = document.getElementById("focusWarn");
  if(!warn) return;
  warn.hidden = false;
  document.getElementById("focusWarnTitle").textContent = "后台服务已断开";
  document.getElementById("focusWarnText").textContent =
    "无法连接本地服务 127.0.0.1:" + (location.port || "8765") +
    "。请重新运行 PetitPad.exe；若刚升级覆盖过，先在任务管理器结束残留的旧进程，避免两个实例抢占端口和手柄。";
}
async function poll(){
  try{
    const data = await workbenchApi.getState();
    pollFails = 0;
    if(data.device || !(lastState && lastState.device && lastState.device.transport === "web")) applyState(data);
    return;
  }catch(err){}
  pollFails++;
  if(pollFails >= 3){ showServiceDown(); return; }
  pollWebGamepad();
}

/* ---------- 绑定全部按钮与控件 ---------- */
document.querySelectorAll(".insp-tab").forEach(btn => { btn.onclick = () => switchTab(btn.dataset.tab); });
document.querySelectorAll("[data-rail]").forEach(btn => {
  btn.onclick = () => {
    const mode = btn.dataset.rail;
    if(mode === "stage") document.querySelectorAll("[data-rail]").forEach(b => b.classList.toggle("active", b === btn));
    else if(mode === "cycle") cycleModel();
    else if(mode === "rumble") triggerRumble();
    else { switchTab(mode); if(mode === "devices") triggerRescan(); }
  };
});
document.getElementById("closeInsp").onclick = () => document.getElementById("shell").classList.add("inspector-closed");
document.getElementById("railToggleInsp").onclick = () => document.getElementById("shell").classList.toggle("inspector-closed");
document.getElementById("railRescan").onclick = triggerRescan;
document.getElementById("capRescan").onclick = triggerRescan;
document.getElementById("capRumble").onclick = triggerRumble;
document.getElementById("avatarCycle").onclick = cycleModel;
document.getElementById("livePill").onclick = () => switchTab("bindings");
document.getElementById("tpModeBtn").onclick = toggleTouchpadMode;
document.getElementById("quickAction").onclick = () => {
  if(workbenchApi.isAndroid && lastState && lastState.android_a11y === false){
    workbenchApi.openAccessibilitySettings();
    return;
  }
  if(lastState && lastState.device) triggerRumble();
  else triggerRescan();
};
const shutBtn = document.getElementById("railShutdown");
if(location.protocol.startsWith("http") && !workbenchApi.isAndroid){
  shutBtn.hidden = false;
  shutBtn.onclick = async () => {
    await workbenchApi.post("/api/shutdown", {});
    document.getElementById("livePillText").textContent = "PetitPad 后台服务已退出，可关闭窗口";
    window.close();
  };
}
document.getElementById("tag").onclick = () => { follow = true; if(lastState){ applyState(lastState); renderSeg(); } else setTag("idle"); };
document.getElementById("power").onclick = async () => {
  enabled = !enabled;
  document.getElementById("power").setAttribute("aria-pressed", String(enabled));
  document.getElementById("power").classList.toggle("paused", !enabled);
  document.getElementById("powerDot").className = "dot " + (enabled ? "on" : "pause");
  document.getElementById("powerText").textContent = enabled ? "已启用" : "已暂停";
  await workbenchApi.post("/api/toggle", {enabled});
};

document.getElementById("captureCancel").onclick = stopCapture;
document.getElementById("captureSave").onclick = saveCapture;
document.getElementById("captureClear").onclick = () => { capture.draft = ""; capture.firstBtn = null; capture.locked = true; updateCaptureUI(); };
document.getElementById("captureRetry").onclick = () => { capture.draft = null; capture.firstBtn = null; capture.locked = false; updateCaptureUI(); };
document.getElementById("resetBindings").onclick = async () => {
  stopCapture();
  bindings = Object.fromEntries(actionsCatalog.map(a => [a.id, a.default_chord]));
  buildOverrides = {...DEFAULT_BUILD_OVERRIDES};
  buildMode = false;
  touchpadSwipes = {up:"map", down:"camera", left:"lomi_trace", right:"memo"};
  const res = await workbenchApi.post("/api/bindings/reset", {});
  if(res && res.bindings) bindings = res.bindings;
  if(res && res.build_overrides) buildOverrides = res.build_overrides;
  if(res && res.touchpad_swipes) touchpadSwipes = res.touchpad_swipes;
  renderActionLists();
  syncTouchpadVisuals();
};

function bindConfigInputs(){
  const push = patch => { syncConfigUI(patch); workbenchApi.post("/api/config", patch); };
  document.getElementById("cfgDzL").oninput = e => push({deadzone_left: parseFloat(e.target.value)});
  document.getElementById("cfgSens").oninput = e => push({look_sensitivity: parseFloat(e.target.value)});
  const lookCurve = document.getElementById("cfgLookCurve");
  const lookSmooth = document.getElementById("cfgLookSmooth");
  const mouseSens = document.getElementById("cfgMouseSens");
  const ctxRight = document.getElementById("cfgCtxRight");
  const ctxTop = document.getElementById("cfgCtxTop");
  if(lookCurve) lookCurve.oninput = e => push({look_curve: parseFloat(e.target.value)});
  if(lookSmooth) lookSmooth.oninput = e => push({look_smoothing: parseFloat(e.target.value)});
  if(mouseSens) mouseSens.oninput = e => push({mouse_mode_sensitivity: parseFloat(e.target.value)});
  if(ctxRight) ctxRight.oninput = e => push({context_button_right_h: parseFloat(e.target.value)});
  if(ctxTop) ctxTop.oninput = e => push({context_button_top_h: parseFloat(e.target.value)});
  const calBtn = document.getElementById("calibrateContextBtn");
  if(calBtn){
    calBtn.onclick = async () => {
      const st = document.getElementById("calibrateCtxStatus");
      calBtn.disabled = true;
      try{
        for(let sec = 3; sec >= 1; sec--){
          if(st) st.textContent = `请切回《星布谷地》并将鼠标停在右上角按钮上… (${sec}s)`;
          await new Promise(r => setTimeout(r, 1000));
        }
        const res = await workbenchApi.post("/api/context-button/calibrate", {});
        if(res && res.ok){
          if(res.config) syncConfigUI(res.config);
          if(st) st.textContent = `校准完成 ✓ 右距=${res.right_h}H 顶距=${res.top_h}H`;
        } else {
          if(st) st.textContent = (res && res.error) ? res.error : "校准失败，请确认游戏在前台";
        }
      } finally {
        calBtn.disabled = false;
      }
    };
  }
  document.getElementById("cfgTpSens").oninput = e => push({touchpad_sensitivity: parseFloat(e.target.value)});
  document.getElementById("cfgTrig").oninput = e => push({trigger_threshold: parseFloat(e.target.value)});
  const trigRel = document.getElementById("cfgTrigRel");
  const trigHold = document.getElementById("cfgTrigHold");
  if(trigRel) trigRel.oninput = e => push({trigger_release: parseFloat(e.target.value)});
  if(trigHold) trigHold.oninput = e => push({trigger_min_hold: parseFloat(e.target.value)});
  document.getElementById("cfgInvertY").onchange = e => push({invert_y: e.target.checked});
  document.getElementById("cfgSwitchA").onchange = e => push({nintendo_confirm_east: e.target.checked});
  document.getElementById("cfgAutoAlt").onchange = e => push({auto_alt_mouse_mode: e.target.checked});
  document.getElementById("cfgSuppressClick").onchange = e => push({suppress_click_while_tool: e.target.checked});
  document.getElementById("cfgMenuNavigation").onchange = e => push({menu_navigation: e.target.checked});
  document.getElementById("cfgAnyWin").onchange = e => push({target_any_window: e.target.checked});
  const hudEnabled = document.getElementById("cfgHudEnabled");
  if(hudEnabled) hudEnabled.onchange = e => push({hud_enabled: e.target.checked});
  const hudOpacity = document.getElementById("cfgHudOpacity");
  if(hudOpacity) hudOpacity.oninput = e => push({hud_opacity: parseFloat(e.target.value)});
}
bindConfigInputs();

/* ---------- 滚轮诊断 ---------- */
function bindWheelTestInputs(){
  const wheelTest = async (direction, btn) => {
    btn.disabled = true;
    try{
      const res = await workbenchApi.post("/api/wheel/test", {direction, count:3});
      const label = document.getElementById("wheelState");
      if(label) label.textContent = res && res.ok ? "已发送 ✓ 看游戏是否滚动" : "发送失败";
    }finally{ btn.disabled = false; }
  };
  const wu = document.getElementById("wheelTestUp");
  if(wu) wu.onclick = () => wheelTest(1, wu);
  const wd = document.getElementById("wheelTestDown");
  if(wd) wd.onclick = () => wheelTest(-1, wd);
}
bindWheelTestInputs();

/* ---------- 启动初始化 ---------- */
const params = new URLSearchParams(location.search);
const demoKind = params.get("kind");
const demoTab = params.get("tab");
const demoMode = params.get("tp");
const demoEdit = params.get("edit");
const demo = params.get("demo") === "1";

drawPad(demoKind ? normalizeKind(demoKind) : "playstation", false);
renderSeg();
syncConfigUI(config);
renderDeviceList([], "");
if(demoTab && TAB_ORDER.includes(demoTab)) switchTab(demoTab);

if(demoKind){ follow = false; setTag("preview"); }
else { setTag("idle"); }

if(window.__BOOT__ && !demo){ applyState(window.__BOOT__); }

if(demo){
  const fakeDevice = demoKind === "switch"
    ? {id:"hid:057E:2009:0", index:0, kind:"switch", name:"Nintendo Switch Pro Controller", vendor:"Nintendo", domestic:false, usb_id:"057E:2009", transport:"hid-usb", connected:true, battery:75, native_hid:true}
    : demoKind === "domestic"
    ? {id:"xinput:0", index:0, kind:"xbox", name:"Flydigi Direwolf 4", vendor:"飞智 Flydigi", domestic:true, usb_id:"3285:0101", transport:"xinput", connected:true, battery:90, native_hid:false}
    : demoKind === "xbox"
    ? {id:"xinput:0", index:0, kind:"xbox", name:"Xbox Wireless Controller", vendor:"Microsoft", domestic:false, usb_id:"045E:0B13", transport:"xinput", connected:true, battery:100, native_hid:false}
    : {id:"hid:054C:0CE6:0", index:0, kind:"playstation", name:"DualSense Wireless Controller", vendor:"Sony", domestic:false, usb_id:"054C:0CE6", transport:"hid-usb", connected:true, battery:95, native_hid:true};
  const tpM = demoMode === "mouse" ? "mouse" : "gesture";
  const fakeReading = {
    connected: true,
    pressed: demoKind === "switch" ? ["east", "r2"]
      : (demoKind === "xbox" || demoKind === "domestic") ? ["l1", "dpad_up"]
      : ["south", "l1"],
    left_stick: [0.55, 0.7], right_stick: [-0.4, 0.25], triggers: [0.62, 0.2],
    touch: {active: demoKind === "playstation" || !demoKind, x: tpM === "mouse" ? 0.34 : 0.5, y: tpM === "mouse" ? 0.45 : 0.28, click: false}
  };
  applyState({
    enabled: true, foreground: false, game_running: true, is_admin: true, game_elevated: true, uipi_blocked: false,
    config, device: fakeDevice, devices: [fakeDevice], reading: fakeReading,
    bindings, touchpad_swipes: touchpadSwipes,
    touchpad: {mode: tpM, last_event: tpM === "mouse" ? "tap_left" : "swipe_up", last_event_at: Date.now()/1000},
    active_actions: (demoKind === "xbox" || demoKind === "domestic") ? ["starbay"] : ["interact"]
  });
  if(demoEdit){
    startCapture(demoEdit);
    capture.draft = "l1+dpad_left";
    capture.locked = true;
    updateCaptureUI();
  }
}

if(workbenchApi.hasAndroidState && !demo){
  workbenchApi.getState().then(data => { if(data) applyState(data); }).catch(() => {});
} else if(location.protocol.startsWith("http") && !demo){
  poll();
  setInterval(poll, 60);
} else if(!demo){
  setInterval(pollWebGamepad, 60);
}
