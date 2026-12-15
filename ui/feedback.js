(() => {
  "use strict";
  const shell = document.querySelector("#shell");
  const rail = shell.querySelector(".rail");
  const button = document.createElement("button");
  button.type = "button";
  button.id = "feedback-open";
  button.className = "rail-btn";
  button.setAttribute("aria-label", "触觉反馈");
  button.innerHTML = '<svg class="ico ico-haptics" aria-hidden="true" width="25" height="25" viewBox="0 0 24 20" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"><line class="w1" x1="3" y1="7.5" x2="3" y2="12.5"/><line class="w2" x1="7.5" y1="4.5" x2="7.5" y2="15.5"/><line class="w3" x1="12" y1="2.2" x2="12" y2="17.8"/><line class="w4" x1="16.5" y1="5" x2="16.5" y2="15"/><line class="w5" x1="21" y1="7.5" x2="21" y2="12.5"/></svg><span class="rail-tip" aria-hidden="true">触觉反馈</span>';
  rail.querySelector('[data-rail="rumble"]').before(button);

  const panel = document.createElement("main");
  panel.id = "feedback";
  panel.hidden = true;
  shell.append(panel);

  const $ = q => panel.querySelector(q);
  const all = q => [...panel.querySelectorAll(q)];
  const pages = ["设备与反馈", "波形与情境", "自适应扳机", "采音与调试", "震动控制"];
  const pageOrder = [4, 0, 1, 2, 3];
  const tracks = {Movement:"移动", Interaction:"交互", Impact:"冲击", Environment:"环境", Interface:"界面", Trigger:"扳机"};
  const groups = {movement:"移动与脚步", collection:"采集与工具", farming:"种植与浇水", building:"建造与拆除", fishing:"钓鱼", impact:"碰撞与落地", interface:"界面交互", environment:"环境触觉"};
  let cfg, state, samples, timer, page = 4, selection = "TreeChop", dirty = false, busy = false, waveSeq = 0, lastCaps = "";

  const api = async (op, body = {}) => {
    const data = await workbenchApi.post("/api/feedback/" + op, body);
    if (!data || data.error) throw Error(data?.error || "请求失败，请检查 PetitPad 是否仍在运行");
    return data;
  };
  function note(s, isError = false){
    const el = $("#fb-message");
    if(!el) return;
    el.textContent = s;
    el.classList.toggle("is-error", isError);
  }
  function control(path, title, options, aria = ""){
    const value = path.split(".").reduce((a, b) => a[b], cfg);
    const attr = `data-bind="${path}"` + (aria ? ` aria-label="${aria}"` : "");
    let input;
    if(typeof value === "boolean"){
      input = `<input type="checkbox" ${attr} ${value ? "checked" : ""}>`;
    } else if(Array.isArray(options)){
      const [lo, hi, step = 1] = options;
      const range = step === .01 && hi === 1;
      input = `<input type="${range ? "range" : "number"}" min="${lo}" max="${hi}" step="${step}" value="${value}" ${attr}>`;
      if(range) input += `<output>${Math.round(value * 100)}%</output>`;
    } else {
      input = `<select ${attr}>${Object.entries(options).map(([k, v]) => `<option value="${k}" ${k === value ? "selected" : ""}>${v}</option>`).join("")}</select>`;
    }
    return `<label><span>${title}</span>${input}</label>`;
  }
  const pct = [0, 1, .01];
  const action = (op, text, cls = "") => `<button type="button" class="${cls}" data-op="${op}">${text}</button>`;
  const scope = (id, label) => `<div class="fb-display"><div class="fb-legend"><b>左握把</b><b>右握把</b><span>${label}</span></div><canvas id="${id}" aria-label="${label}"></canvas></div>`;

  const routes = {none:"关闭", l2:"L2", r2:"R2", both:"双侧"};
  const mainActions = {
    Footstep:"走路与奔跑", JumpTakeoff:"起跳与翻越", Landing:"落地",
    TreeChop:"砍树", MiningHit:"采矿", FishingBite:"鱼上钩", FishingPull:"收线"
  };

  function controls(){
    const row = (id, name) => {
      const base = "effects." + id;
      const jump = id === "JumpTakeoff" || id === "Landing";
      return `<div class="fb-action-line" data-effect="${id}"${jump ? " data-jump" : ""}>
        ${control(base + ".enabled", name)}
        ${control(base + ".gain", "", pct, name + "强度")}
        ${id === "Footstep" && cfg.mode !== "event"
            ? '<span class="fb-no-route">跟随音频</span>'
            : control(base + ".trigger", "", routes, name + "关联扳机")}
        <button type="button" data-edit="${id}" aria-label="编辑${name}波形">编辑</button>
      </div>`;
    };
    const channel = (id, name) => `<div class="fb-channel" data-channel="${id}">
      ${control("outputs." + id + ".enabled", name)}
      ${control("outputs." + id + ".gain", "", pct, name + "强度")}
    </div>`;
    return `<div class="fb-grid fb-controls">
      <section class="fb-actions-panel">
        <h2>动作震动</h2>
        <div class="fb-action-line fb-column-names" aria-hidden="true"><span>动作</span><span>强度</span><span>关联扳机</span><span>波形</span></div>
        ${row("Footstep", mainActions.Footstep)}
        <div class="fb-jump">${control("jump", "跳跃总开关")}<span>同时控制起跳和落地</span></div>
        ${Object.entries(mainActions).slice(1).filter(([id]) => cfg.effects[id]).map(([id, name]) => row(id, name)).join("")}
        <details class="fb-other">
          <summary>其他动作与环境音效</summary>
          <p>这些动作需要在事件或混合模式下匹配已标注的声音样本。</p>
          ${Object.values(cfg.effects).filter(e => !(e.id in mainActions)).map(e => row(e.id, e.name)).join("")}
        </details>
        <p>关闭动作会同时停用对应的握把和扳机反馈。只想保留握把时，将关联扳机设为「关闭」。</p>
      </section>
      <div class="fb-col">
        <section>
          <h2>全局设置</h2>
          ${control("enabled", "自动触觉反馈")}
          ${control("gain", "全局强度", pct)}
          <p id="fb-quick-hint"></p>
        </section>
        <section>
          <div class="fb-control-head">${control("grips", "握把震动")}</div>
          ${channel("left", "左握把")}${channel("right", "右握把")}
          <div class="fb-row">${action("rumble", "测试握把")}${action("cut", "停止测试")}</div>
        </section>
        <section>
          <div class="fb-control-head">${control("triggers", "自适应扳机")}</div>
          ${channel("l2", "左扳机 L2")}${channel("r2", "右扳机 R2")}
          <div class="fb-row">${action("l2", "测试 L2")}${action("r2", "测试 R2")}${action("cut", "立即复位")}</div>
          <p>在「自适应扳机」页调节阻力、振动频率和行程。测试会先保存设置。</p>
        </section>
      </div>
    </div>`;
  }

  function syncControls(){
    const muted = [];
    const active = {};
    all("[data-channel]").forEach(line => {
      const id = line.dataset.channel;
      const trigger = id === "l2" || id === "r2";
      const on = trigger ? cfg.triggers : cfg.grips;
      const side = cfg.outputs[id];
      line.querySelector('[type="checkbox"]').disabled = !on;
      line.querySelector('[type="range"]').disabled = !on || !side.enabled;
      line.classList.toggle("is-muted", !on || !side.enabled);
      active[id] = on && side.enabled && side.gain && cfg.gain;
      if(trigger && (cfg[id].mode === "off" || !cfg[id].force || !cfg.tracks.Trigger.enabled || !cfg.tracks.Trigger.gain)){
        if(active[id]) muted.push(id.toUpperCase());
        active[id] = false;
      }
    });
    all("[data-effect]").forEach(line => {
      const effect = cfg.effects[line.dataset.effect];
      const blocked = line.hasAttribute("data-jump") && !cfg.jump;
      const track = cfg.tracks[effect.track];
      const silent = !track.enabled || !track.gain;
      if(silent && effect.enabled && !muted.includes(tracks[effect.track])) muted.push(tracks[effect.track]);
      line.querySelector('[type="checkbox"]').disabled = blocked;
      line.querySelectorAll("select, [type=range]").forEach(el => el.disabled = blocked || !effect.enabled);
      line.classList.toggle("is-muted", blocked || !effect.enabled || silent);
    });
    const noTriggers = !!(state && state.usb && state.supportsTriggers === false);
    $('[data-op="rumble"]').disabled = !active.left && !active.right;
    for(const id of ["l2","r2"]) $(`[data-op="${id}"]`).disabled = noTriggers || !active[id];
    const capNote = noTriggers ? " 当前手柄支持双握把震动，自适应扳机仅 USB DualSense 可用。" : "";
    $("#fb-quick-hint").textContent = (!cfg.enabled ? "自动反馈已关闭，仍可手动测试。" :
      muted.length ? "请检查已静音的分轨或预设（" + muted.join("、") + "）。" :
      "调整后点「保存设置」生效。关闭开关会保留原来的强度。") + capNote;
  }

  function home(){
    const c = control;
    return `<div class="fb-grid">
      <div class="fb-col">
        <section>
          <h2>实时输出</h2>
          ${scope("fb-live", "最近 10 ms")}
          <p id="fb-output"></p>
          <div class="fb-row">${action("rumble", "震动测试")}${action("ch3", "左握把试听")}${action("ch4", "右握把试听")}</div>
          <div id="fb-verify"><p>分别试听左右握把，确认方向正确且扬声器无明显出声后启用音频触觉。</p>${action("verify", "确认声道正确", "primary")}</div>
        </section>
        <section>
          <h2>分轨控制</h2>
          <div class="fb-track fb-sub"><span>轨道</span><span>强度</span><span>优先级</span></div>
          ${Object.entries(tracks).map(([id, title]) => `<div class="fb-track">${c("tracks." + id + ".enabled", title)}${c("tracks." + id + ".gain", "", pct)}${c("tracks." + id + ".priority", "", [0, 100])}</div>`).join("")}
        </section>
      </div>
      <div class="fb-col">
        <section>
          <h2>全局设置</h2>
          ${c("enabled", "自动触觉反馈")}
          ${c("gain", "全局强度", pct)}
          ${c("mode", "驱动模式", {audio:"音频驱动", event:"事件驱动", mixed:"混合驱动"})}
          ${c("pause", "游戏失焦时暂停")}
          ${c("triggers", "自适应扳机")}
          <p id="fb-mode"></p>
          <div class="fb-reset-slot">${action("reset", "恢复默认设置")}</div>
        </section>
        <section>
          <h2>游戏音频与步伐检测</h2>
          <div id="fb-device" class="fb-info"></div>
          ${c("dsp.stepGate", "步伐阈值（0 为宽频）", [0, 500])}
          <details class="fold-note">
            <summary>展开滤波与动态高级参数</summary>
            <div class="fb-fold-inner">
              ${c("dsp.highPass", "高通频率 (Hz)", [15, 150])}
              ${c("dsp.lowPass", "低通频率 (Hz)", [60, 400])}
              ${c("dsp.gate", "噪声门", [0, .1, .00005])}
              ${c("dsp.threshold", "压缩阈值", [.01, .8, .01])}
              ${c("dsp.boost", "音频增益", [0, 6, .1])}
              ${c("dsp.background", "背景保留量", [0, 1, .001])}
            </div>
          </details>
        </section>
      </div>
    </div>`;
  }

  function picker(){
    return `<label>情境素材<select id="fb-picker">${Object.entries(groups).map(([id, g]) => `<optgroup label="${g}">${Object.values(cfg.effects).filter(e => e.group === id).map(e => `<option value="${e.id}" ${e.id === selection ? "selected" : ""}>${e.name}</option>`).join("")}</optgroup>`).join("")}</select></label>`;
  }

  function edit(){
    const e = cfg.effects[selection];
    const c = (key, title, opts) => control("effects." + selection + "." + key, title, opts);
    return `<div class="fb-grid">
      <div class="fb-col">
        <section>
          <h2>${groups[e.group]} · ${e.name}</h2>
          ${scope("fb-wave", "已保存波形 · " + e.ms + " ms")}
          <p>手动试听可预览已关闭的动作，仍遵守握把和扳机输出开关。</p>
          <div class="fb-row">${action("preview", "保存并试听", "primary")}${action("cut", "停止试听")}</div>
        </section>
        <section>
          <h2>振幅包络</h2>
          <div class="fb-fields">
            ${c("attack", "起音 (ms)", [0, 1000])}${c("decay", "衰减 (ms)", [0, 1000])}
            ${c("sustain", "持续强度", pct)}${c("release", "释放 (ms)", [5, 1000])}
          </div>
          ${c("left", "左侧强度", pct)}${c("right", "右侧强度", pct)}
        </section>
      </div>
      <div class="fb-col">
        <section>
          <h2>素材参数</h2>
          ${picker()}
          ${c("enabled", "事件启用")}
          ${c("gain", "动作强度", pct)}
          ${c("wave", "波形", {sine:"正弦", pulse:"脉冲", noise:"带限噪声", sweep:"扫频", wav:"WAV 素材"})}
          ${c("hz", "频率 (Hz)", [25, 320])}${c("endHz", "扫频终点 (Hz)", [25, 320])}
          ${c("ms", "时长 (ms)", [30, 3000])}${c("repeats", "脉冲段数", [1, 8])}
          <label for="fb-wav">导入 WAV（PCM16 · 最长 3 秒）</label>
          <input type="file" class="fb-file" id="fb-wav" accept=".wav,audio/wav">
          <p>${e.wav ? "已关联素材 " + e.wav.slice(0, 10) : "支持单、双或四声道，四声道自动取后两路。"}</p>
        </section>
        <section>
          <h2>事件规则</h2>
          <p>${tracks[e.track]}轨道 · 有操作上下文与匹配样本时自动触发。</p>
          ${c("priority", "事件优先级", [0, 100])}
          ${c("cooldown", "冷却 (ms)", [50, 10000])}
          ${c("trigger", "关联扳机", {none:"不启用", l2:"L2", r2:"R2", both:"双侧"})}
        </section>
      </div>
    </div>`;
  }

  function triggers(){
    return `<section>${control("triggers", "启用自适应扳机")}<p id="fb-trig-note">阻力上限 4 档。R2 振动第 4 档在砍树与采矿时会加重前 200 毫秒。请在「波形与情境」试听砍树或采矿。单侧测试持续 2 秒，可随时复位。</p></section>
      <div class="fb-pair">${["l2", "r2"].map(id => {
        const c = (key, title, opts) => control(id + "." + key, title, opts);
        return `<section>
          <h2>${id.toUpperCase()} · ${id === "l2" ? "左扳机" : "右扳机"}</h2>
          ${c("mode", "效果预设", {off:"关闭", fixed:"固定阻力", segmented:"分段阻力", ramp:"渐进阻力", dynamic:"动态阻力", vibration:"振动"})}
          ${c("force", "阻力 / 振幅档位", [0, 4])}
          ${c("start", "起始位置", [0, 9])}
          ${c("end", "结束位置", [0, 9])}
          ${c("frequency", "振动频率 (Hz)", [1, 100])}
          <div class="fb-row">${action(id, "测试 " + id.toUpperCase(), "primary")}${action("cut", "立即复位")}</div>
        </section>`;
      }).join("")}</div>`;
  }

  function debug(){
    return `<div class="fb-grid">
      <div class="fb-col">
        <section>
          <h2>游戏音频频谱</h2>
          <div class="fb-display">
            <div class="fb-legend"><b>实时 FFT</b><span>0 – 5.9 kHz</span></div>
            <canvas id="fb-fft" aria-label="实时频谱"></canvas>
          </div>
          <pre id="fb-log"></pre>
        </section>
        <section>
          <h2>识别记录</h2>
          <pre id="fb-events"></pre>
        </section>
      </div>
      <div class="fb-col">
        <section>
          <h2>采集与标注</h2>
          <p>点击后延迟 6 秒录制 2 秒，请切回游戏。样本仅保存在本机。</p>
          ${action("record", "准备录制", "primary")}
          <p id="fb-record"></p>
          <div id="fb-clip" class="fb-display">
            <canvas id="fb-sample" aria-label="录音波形"></canvas>
            <canvas id="fb-spec" aria-label="录音瞬态频谱"></canvas>
          </div>
          ${picker()}
          <div class="fb-row">${action("positive", "标为正样本", "primary")}${action("negative", "标为负样本")}</div>
        </section>
        <section>
          <h2>本地样本 · ${Object.keys(samples).length}</h2>
          ${Object.entries(samples).map(([key, item]) => `<div class="fb-sample-row"><span>${cfg.effects[item.event].name} · ${item.positive ? "正样本" : "负样本"} · ${key.slice(-6)}</span><button type="button" data-remove="${key}">删除</button></div>`).join("") || "<p>暂无已标注样本。</p>"}
          <div class="fb-row">${action("export", "导出数据集和记录")}</div>
        </section>
      </div>
    </div>`;
  }

  function draw(id, left = [], right = [], spec = false, dual = false){
    const canvas = $("#" + id);
    if(!canvas || !canvas.clientWidth) return;
    const ratio = window.devicePixelRatio || 1;
    const w = canvas.width = canvas.clientWidth * ratio;
    const h = canvas.height = canvas.clientHeight * ratio;
    const ctx = canvas.getContext("2d");
    ctx.strokeStyle = "#DCE8F9";
    ctx.lineWidth = ratio;
    for(let i = 1; i < 8; i++){
      ctx.beginPath(); ctx.moveTo(i * w / 8, 0); ctx.lineTo(i * w / 8, h); ctx.stroke();
    }
    const series = (dual || right.length) ? [left, right] : [left];
    series.forEach((data, j) => {
      const y = h * (j + .5) / series.length;
      ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y);
      ctx.strokeStyle = "#BFD5F2"; ctx.stroke();
      if(!data.length) return;
      ctx.strokeStyle = ctx.fillStyle = j ? "#0B84A5" : "#1660D6";
      ctx.lineWidth = ratio * 1.5;
      ctx.beginPath();
      const scale = spec ? Math.max(.0001, ...data) : (dual || right.length) ? .48 : 32768;
      data.forEach((v, i) => {
        const x = w * i / data.length;
        if(spec) ctx.fillRect(x, h, Math.max(1, w / data.length - 2), -.92 * h * v / scale);
        else ctx.lineTo(x, y - v / scale * h * .45 / series.length);
      });
      if(!spec) ctx.stroke();
    });
  }

  function syncNavSlider(){
    const slider = $("#fb-nav-slider");
    if(slider) slider.style.transform = `translateX(${pageOrder.indexOf(page) * 100}%)`;
    all("nav button").forEach(el => el.setAttribute("aria-pressed", String(Number(el.dataset.page) === page)));
  }

  function render(){
    $("#fb-body").innerHTML = [home, edit, triggers, debug, controls][page]();
    if(page === 4) syncControls();
    syncNavSlider();
    all(".fb-track input").forEach(el => {
      const [, id, k] = el.dataset.bind.split(".");
      el.setAttribute("aria-label", tracks[id] + ({enabled:"启用", gain:"强度", priority:"优先级"})[k]);
    });
    if(page === 1){
      const seq = ++waveSeq;
      api("wave", {id: selection})
        .then(w => { if(seq === waveSeq && page === 1) draw("fb-wave", w.left, w.right, false, true); })
        .catch(e => note(e.message, true));
    }
    live();
  }

  function live(){
    const s = state;
    if(!s) return;
    const outTone = !s.running || s.paused ? "danger" : (s.output && s.output !== "已停止" ? "ok" : "");
    const devLabel = s.deviceName || "USB DualSense";
    const supportsHd = s.supportsHd !== false;
    const supportsTriggers = s.supportsTriggers !== false;
    const chips = [
      `<span class="fb-chip ${s.usb ? "blue" : "warn"}">${s.usb ? devLabel + " 已连接" : "未连接支持震动的手柄"}</span>`,
      `<span class="fb-chip ${outTone}">${!s.running ? "引擎未运行" : s.paused ? "已紧急停止" : (s.output || "检测中")}</span>`,
      s.capture ? `<span class="fb-chip">${s.capture}</span>` : "",
      (s.usb && supportsHd) ? `<span class="fb-chip ${s.verified ? "ok" : "warn"}">${s.verified ? "声道已确认" : "待确认声道"}</span>` : ""
    ];
    $("#fb-status").innerHTML = chips.filter(Boolean).join("");
    const emg = $("#fb-emergency");
    emg.textContent = s.paused ? "恢复反馈" : "停止全部";
    emg.classList.toggle("is-paused", !!s.paused);
    const capsKey = `${!!s.usb}:${supportsHd}:${supportsTriggers}`;
    if(page === 4 && capsKey !== lastCaps){
      lastCaps = capsKey;
      syncControls();
    }
    if(page === 0){
      $("#fb-device").textContent = s.format || "请连接 USB DualSense、Xbox / 国产 XInput 手柄或 Switch Pro。";
      $("#fb-mode").textContent = ({
        audio: "跟随游戏声音。砍树与采矿时按 R2/RT/ZR 至命中。钓鱼时松开抛竿，等握把猛震再按住收线。按 A/× 跳跃或翻越成功后触发起跳轻触与落地主震。步伐阈值设为 0 恢复宽频冲击。",
        event: "仅播放匹配的情境素材。",
        mixed: "降低背景强度，优先播放匹配的情境素材。"
      })[cfg.mode];
      $("#fb-output").textContent = s.voices?.length ? "正在播放 " + s.voices.join(" / ") : "手动测试可在游戏外直接验证。";
      $("#fb-verify").hidden = !s.usb || !supportsHd || !!s.verified;
      for(const op of ["ch3", "ch4"]){
        const btn = $(`[data-op="${op}"]`);
        if(btn) btn.disabled = !!(s.usb && !supportsHd);
      }
      draw("fb-live", s.left || [], s.right || [], false, true);
    }
    if(page === 2){
      const noTrig = !!(s.usb && !supportsTriggers);
      for(const op of ["l2", "r2"]){
        const btn = $(`[data-op="${op}"]`);
        if(btn) btn.disabled = noTrig;
      }
      const trigNote = $("#fb-trig-note");
      if(trigNote){
        trigNote.textContent = noTrig
          ? `当前连接的 ${devLabel} 不支持自适应扳机（仅 USB DualSense 可用）；握把震动不受影响。`
          : "阻力上限 4 档。R2 振动第 4 档在砍树与采矿时会加重前 200 毫秒。请在「波形与情境」试听砍树或采矿。单侧测试持续 2 秒，可随时复位。";
      }
    }
    if(page === 3){
      draw("fb-fft", s.spectrum || [], [], true);
      const a = s.stats || [];
      $("#fb-log").textContent = [
        "设备  " + (s.usb ? `${devLabel} (${s.deviceKind || "dualsense"})` : "未连接"),
        "PetitPlanet PID  " + (s.pid || "未识别") + "   " + (s.foreground ? "前台" : "非前台"),
          "钓鱼  " + ({cast:"核对抛竿声", wait:"等待上钩", hooked:"已检测到上钩声", reel:"核对收线声", pull:"收线中"}[s.fishing] || "待检测"),
          "跳跃  " + ({wait_takeoff:"核对起跳声", airborne:"空中等待落地"}[s.vault] || "待检测"),
        "节奏估计  " + (["待检测", "慢走", "正常", "奔跑"][s.gait || 0]) + "    间隔  " + (s.period || "—") + " ms    冲击数  " + (s.impulses || 0),
        s.format, s.endpoint?.id, "当前素材  " + (s.voices?.join(" / ") || "无"),
        "事件队列  " + s.queue + "/16    丢弃  " + s.dropped + "    动作过期  " + (s.expiredFrames ?? 0) + "    HID 错误  " + s.hidErrors,
        "映射延迟峰值  " + (s.maxInputLagMs ?? 0) + " ms    卡顿保持  " + (s.stalls ?? 0) + "    背景限流  " + (s.bgLimits ?? 0) + "    动作限流  " + (s.voiceLimits ?? 0),
        "采集缓存帧  " + (a[0] ?? "—") + " / 5760    追帧  " + (s.captureCatchups ?? 0) + "    欠载  " + (a[1] ?? "—") + "    溢出  " + (a[2] ?? "—"),
        "渲染见空  " + (a[4] ?? "—") + "    写满  " + (s.full ?? "—"),
        "RMS  " + (s.rms?.toFixed(5) ?? "—") + "    单块软件处理  " + (s.processingMs ?? "—") + " ms",
        ...(s.interrupts?.length ? ["最近中断  " + s.interrupts.slice(-4).map(x => new Date(x.time * 1000).toLocaleTimeString() + " " + x.reason + (x.detail ? "(" + x.detail + ")" : "")).join(" · ")] : []),
        s.configError, ...(s.errors || [])
      ].filter(Boolean).join("\n");
      $("#fb-events").textContent = s.log?.length
        ? s.log.map(x => new Date(x.time * 1000).toLocaleTimeString() + "  " + x.event + "  候选 " + x.candidate + "  相似度 " + x.confidence + "  竞争项 " + x.rival).join("\n")
        : "暂无识别记录。标注正负样本后再观察匹配结果。";
      $("#fb-record").textContent = s.recording ? "准备或录制中，请切回游戏" : s.clip ? "已录制，检查波形与频谱后标注" : "暂无片段";
      $("#fb-clip").hidden = !s.clip;
      if(s.clip){
        draw("fb-sample", s.clipWave || []);
        draw("fb-spec", s.clipSpectrum || [], [], true);
      }
    }
  }

  async function fetchState(full = false){
    const response = await fetch("/api/feedback" + (full ? "" : "/state"), {cache: "no-store"});
    const s = await response.json();
    if(s.error) throw Error(s.error);
    state = s;
    if(full){ cfg = s.config; samples = s.samples; dirty = false; render(); }
    else live();
  }

  function close(restoreFocus = true){
    panel.hidden = true;
    shell.classList.remove("feedback-open");
    button.classList.remove("active");
    clearTimeout(timer);
    if(restoreFocus) button.focus();
  }

  async function poll(){
    if(panel.hidden) return;
    try{ await fetchState(); } catch(e){ note(e.message, true); }
    if(!panel.hidden) timer = setTimeout(poll, 120);
  }

  button.onclick = async () => {
    if(!panel.hidden){ close(true); return; }
    panel.hidden = false;
    shell.classList.add("feedback-open");
    button.classList.add("active");
    panel.innerHTML = `<div class="fb-wrap"><header>
      <div class="fb-top">
        <div class="fb-title-group"><h1>触觉反馈</h1></div>
        <div class="fb-actions">
          ${action("save", "保存设置", "primary")}
          ${action("close", "返回手柄")}
          <span class="fb-emergency-slot"><button type="button" id="fb-emergency" class="danger">停止全部</button></span>
        </div>
      </div>
      <div id="fb-status">正在检测设备…</div>
      <nav class="fb-nav-bar" aria-label="触觉设置">
        <span class="fb-nav-slider" id="fb-nav-slider" aria-hidden="true"></span>
        ${pageOrder.map(i => `<button type="button" data-page="${i}">${pages[i]}</button>`).join("")}
      </nav>
    </header><div id="fb-message" role="status"></div><div id="fb-body"></div></div>`;
    syncNavSlider();
    try{
      if(!cfg || !dirty) await fetchState(true); else render();
      if(state?.configError) note(state.configError, true);
      else if(dirty) note("修改尚未保存");
      $("#fb-emergency").focus({preventScroll: true});
      poll();
    } catch(e){
      note(e.message, true);
    }
  };

  rail.addEventListener("click", ev => {
    if(!panel.hidden && !button.contains(ev.target)) close(false);
  }, true);
  panel.addEventListener("keydown", ev => { if(ev.key === "Escape") close(true); });

  panel.addEventListener("input", ({target: el}) => {
    if(!el.dataset.bind) return;
    const parts = el.dataset.bind.split("."), k = parts.pop();
    const obj = parts.reduce((a, b) => a[b], cfg);
    if(el.type === "checkbox"){
      obj[k] = el.checked;
    } else if(el.tagName === "SELECT"){
      obj[k] = el.value;
    } else {
      if(Number.isNaN(el.valueAsNumber)) return;
      obj[k] = el.valueAsNumber;
    }
    if(el.type === "range") el.nextElementSibling.value = Math.round(obj[k] * 100) + "%";
    if(page === 4) syncControls();
    dirty = true;
    note("修改尚未保存");
    live();
  });

  panel.addEventListener("change", async ({target: el}) => {
    if(el.id === "fb-picker"){ selection = el.value; render(); }
    if(el.id === "fb-wav" && el.files.length){
      try{
        const file = el.files[0];
        if(file.size > 1160000) throw Error("文件过大，请选择 3 秒以内的 PCM16 WAV");
        const data = await new Promise((ok, fail) => {
          const r = new FileReader();
          r.onload = () => ok(r.result.split(",")[1]);
          r.onerror = () => fail(r.error);
          r.readAsDataURL(file);
        });
        const result = await api("import", {data});
        Object.assign(cfg.effects[selection], {wave: "wav", wav: result.wav});
        dirty = true;
        render();
        note("WAV 已导入，保存后可试听");
      } catch(e){
        el.value = "";
        note(e.message, true);
      }
    }
  });

  async function save(){
    if(!dirty) return;
    await api("save", {config: cfg});
    dirty = false;
    render();
  }

  panel.addEventListener("click", async ev => {
    const el = ev.target.closest("button");
    if(!el) return;
    const {op, remove, page: target} = el.dataset;
    if(op === "close"){ close(true); return; }
    if(el.id === "fb-emergency"){
      try{
        await api(state?.paused ? "resume" : "stop");
        await fetchState();
        note(state.paused ? "已停止所有反馈" : "反馈已恢复");
      } catch(e){
        note(e.message, true);
      }
      return;
    }
    if(!cfg || busy) return;
    if(target !== undefined || el.dataset.edit){
      if(el.dataset.edit) selection = el.dataset.edit;
      page = el.dataset.edit ? 1 : Number(target);
      panel.scrollTop = 0;
      render();
      return;
    }
    busy = true;
    try{
      if(remove){
        if(!confirm("删除这个样本和录音？")) return;
        await api("remove", {key: remove});
        await fetchState(true);
        note("已删除样本");
      } else if(op === "reset"){
        if(!confirm("恢复触觉设置？已采集样本和原有键位将保留。")) return;
        await api("reset");
        await fetchState(true);
        note("已恢复默认设置");
      } else if(op === "save"){
        await save();
        note("设置已保存");
      } else if(op === "export"){
        note("已导出到 " + (await api("export")).path);
      } else if(op === "positive" || op === "negative"){
        await save();
        await api("label", {event: selection, positive: op === "positive"});
        await fetchState(true);
        note("已保存样本");
      } else if(op === "cut"){
        await api("cut");
        note("已停止试听并复位");
      } else if(op){
        await save();
        await api(op, {id: selection});
        note(op === "verify" ? "已确认当前端点" : op === "record" ? "6 秒后开始录制，请切回游戏" : "已提交测试，请检查手柄响应");
      }
    } catch(e){
      note(e.message, true);
    } finally {
      busy = false;
    }
  });

  const fbParams = new URLSearchParams(location.search);
  if(fbParams.get("view") === "feedback"){
    const p = Number(fbParams.get("page"));
    if(fbParams.has("page") && Number.isInteger(p) && p >= 0 && p < pages.length) page = p;
    button.click();
  }
})();
