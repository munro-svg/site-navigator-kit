(function () {
  if (window.top !== window || document.getElementById("pku-library-mvp-root")) return;

  const host = document.createElement("div");
  host.id = "pku-library-mvp-root";
  host.hidden = true;
  const root = host.attachShadow({mode: "closed"});
  function icon(path) {
    return '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="' + path + '"/></svg>';
  }
  const book = icon("M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14");
  const picture = icon("M5 3h14q2 0 2 2v14q0 2-2 2H5q-2 0-2-2V5q0-2 2-2ZM3 17l5-5 4 4 5-6 4 5M9 8a1 1 0 1 0-2 0 1 1 0 1 0 2 0");
  const thumb = icon("M7 10v11H3V10h4l4-5V2c3 0 4 2 3 7h5q3 0 2 4l-1.5 6q-.5 2-3 2H7");
  root.innerHTML = `
    <button class="pku-mvp-launcher" aria-label="打开北大图书馆导航">${book}</button>
    <section class="pku-mvp-panel" aria-label="北大图书馆导航" hidden>
      <header class="pku-mvp-header">
        <strong>北大图书馆导航</strong>
        <div class="pku-mvp-actions">
          <button class="pku-mvp-new">清除对话</button>
          <button class="pku-mvp-theme" aria-expanded="false" aria-controls="wallpaper">${picture}壁纸设置</button>
          <button class="pku-mvp-close" aria-label="收起对话">${icon("M6 6l12 12M18 6 6 18")}</button>
        </div>
      </header>
      <section id="wallpaper" aria-label="壁纸设置" hidden>
        <div class="pku-mvp-actions">
          <button class="choose">选择图片</button><button class="reset">恢复默认</button>
          <button class="remove">移除图片</button>
          <input type="file" accept="image/jpeg,image/png,image/webp,image/gif,image/avif" hidden>
        </div>
        <label>背景模糊<input type="range" name="wallpaperBlur" min="0" max="24" value="8"><output></output></label>
        <label>白色蒙版<input type="range" name="wallpaperMask" min="25" max="95" value="60"><output></output></label>
        <small>图片居中裁剪，仅保存在当前浏览器中。</small>
        <div role="status"></div>
      </section>
      <div class="pku-mvp-messages"><div class="pku-mvp-message system">你好！告诉我你想完成什么，我帮你找到相关页面。</div></div>
      <form class="pku-mvp-controls">
        <select class="pku-mvp-identity" aria-label="身份（可选）">
          <option value="">身份（可选）</option><option value="student">学生</option><option value="faculty">教师/教职工</option><option value="postdoc">博士后</option><option value="alumnus">校友</option><option value="visitor">校外个人</option><option value="institution">机构/团体</option>
        </select>
        <div class="pku-mvp-input-row">
          <div class="pku-mvp-editor">
            <textarea class="pku-mvp-input" aria-label="输入问题" placeholder="输入问题，按回车发送" rows="1"></textarea>
            <button type="button" class="pku-mvp-resize" aria-label="拖动或用方向键调整输入框大小">${icon("M4 12l8-8M4 19 19 4M11 19l8-8")}</button>
          </div>
          <button class="pku-mvp-send" type="submit">发送</button>
        </div>
      </form>
    </section>`;
  const styles = document.createElement("link");
  styles.rel = "stylesheet";
  styles.href = chrome.runtime.getURL("content.css");
  styles.onload = () => { host.hidden = false; };
  root.prepend(styles);
  document.documentElement.appendChild(host);
  for (const type of ["keydown", "keypress", "keyup", "input", "click"]) {
    root.addEventListener(type, event => event.stopPropagation());
  }

  const launcher = root.querySelector(".pku-mvp-launcher");
  const panel = root.querySelector(".pku-mvp-panel");
  const close = root.querySelector(".pku-mvp-close");
  const messages = root.querySelector(".pku-mvp-messages");
  const form = root.querySelector(".pku-mvp-controls");
  const input = root.querySelector(".pku-mvp-input");
  const identity = root.querySelector(".pku-mvp-identity");
  const send = root.querySelector(".pku-mvp-send");
  const themeButton = root.querySelector(".pku-mvp-theme");
  const greeting = messages.firstElementChild;
  let turns = [];
  let active = null;
  let retryButton = null;
  let following = true;
  messages.addEventListener("scroll", () => {
    following = messages.scrollHeight - messages.clientHeight - messages.scrollTop <= 12;
  });
  function scrollIfFollowing() {
    if (following && !panel.hidden) messages.scrollTop = messages.scrollHeight;
  }

  root.querySelector(".pku-mvp-new").addEventListener("click", () => {
    if (active) release(active);
    retryButton = null;
    following = true;
    turns = [];
    messages.replaceChildren(greeting);
    input.value = "";
    fitInput();
    identity.value = "";
    send.disabled = false;
    input.focus();
  });

  function rememberTurn(data, query, selectedIdentity) {
    if (!data.request_id || !data.results?.length) return;
    const pages = data.sources?.length ? data.sources : data.results;
    const titles = pages.slice(0, 5).map(result => Array.from(result.title).slice(0, 80).join(""));
    const answer = data.answer || pages.map(result => result.response_text || result.content || result.title).join("\n");
    turns.push({
      request_id: data.request_id, query, identity: selectedIdentity,
      titles, answer: Array.from(answer).slice(0, 320).join("")
    });
    turns = turns.slice(-5);
  }
  async function post(action, payload) {
    const result = await chrome.runtime.sendMessage({action, payload});
    if (!result || result.error) throw new Error(result?.error || "请刷新网页后重新打开插件");
    return result.data;
  }
  setupLibraryWallpaper(root, panel, launcher, themeButton);
  const handle = root.querySelector(".pku-mvp-resize");
  let manualHeight = 0;
  let drag = null;
  function fitInput() {
    if (panel.hidden) return;
    const maxHeight = Math.max(40, Math.floor(panel.clientHeight * 0.34));
    manualHeight = Math.min(manualHeight, maxHeight);
    input.style.height = "0px";
    input.style.height = Math.min(maxHeight, Math.max(40, manualHeight, input.scrollHeight + 2)) + "px";
    scrollIfFollowing();
  }
  function resize(width, height) {
    panel.style.width = Math.min(720, Math.max(310, width)) + "px";
    manualHeight = Math.max(40, height);
    fitInput();
  }
  handle.addEventListener("pointerdown", event => {
    if (!event.isPrimary || event.button !== 0) return;
    event.preventDefault();
    handle.setPointerCapture(event.pointerId);
    drag = {id: event.pointerId, left: event.clientX, top: event.clientY,
      width: panel.offsetWidth, height: input.offsetHeight};
  });
  handle.addEventListener("pointermove", event => {
    if (drag?.id !== event.pointerId) return;
    resize(drag.width + drag.left - event.clientX, drag.height + drag.top - event.clientY);
  });
  handle.addEventListener("lostpointercapture", () => { drag = null; });
  handle.addEventListener("keydown", event => {
    if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(event.key)) return;
    event.preventDefault();
    const horizontal = event.key === "ArrowLeft" ? 20 : event.key === "ArrowRight" ? -20 : 0;
    const vertical = event.key === "ArrowUp" ? 16 : event.key === "ArrowDown" ? -16 : 0;
    resize(panel.offsetWidth + horizontal, input.offsetHeight + vertical);
  });
  input.addEventListener("input", fitInput);
  window.addEventListener("resize", fitInput);
  launcher.addEventListener("click", () => {
    launcher.hidden = true;
    panel.hidden = false;
    fitInput();
    input.focus();
  });
  close.addEventListener("click", () => {
    for (const cancel of messages.querySelectorAll(".pku-mvp-feedback form:not([hidden]) [type=button]")) {
      cancel.click();
    }
    panel.hidden = true;
    launcher.hidden = false;
    launcher.focus();
  });
  input.addEventListener("keydown", (event) => {
    event.stopPropagation();
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
      event.preventDefault();
      if (!event.repeat && !active) form.requestSubmit();
    }
  });
  for (const type of ["keypress", "keyup"]) input.addEventListener(type, event => event.stopPropagation());

  function addMessage(text, type) {
    const node = document.createElement("div");
    node.className = `pku-mvp-message ${type}`;
    node.textContent = text;
    messages.appendChild(node);
    messages.scrollTop = messages.scrollHeight;
    return node;
  }

  function sourceLink(source, inline) {
    const link = document.createElement("a");
    link.className = inline ? "pku-mvp-cite" : "pku-mvp-source";
    link.href = source.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = inline ? `[${source.number}]` : `[${source.number}] ${source.title} ↗`;
    link.title = source.title;
    return link;
  }

  function addAnswer(message, data) {
    message.replaceChildren();
    const sources = new Map(data.sources.map(source => [source.number, source]));
    for (const block of data.paragraphs) {
      const paragraph = document.createElement("p");
      paragraph.className = "pku-mvp-paragraph";
      paragraph.textContent = block.text;
      for (const number of block.citations) {
        paragraph.appendChild(sourceLink(sources.get(number), true));
      }
      message.appendChild(paragraph);
    }
    const heading = document.createElement("div");
    heading.className = "pku-mvp-sources-heading";
    heading.textContent = "参考来源（可点击跳转）";
    message.appendChild(heading);
    for (const source of data.sources) message.appendChild(sourceLink(source, false));
  }

  function addFeedback(message, data) {
    const toolbar = document.createElement("div");
    toolbar.className = "pku-mvp-feedback";
    toolbar.innerHTML = `
      <div class="pku-mvp-actions">
        <button aria-label="有帮助" class="up">${thumb}</button>
        <button aria-label="没有帮助" class="down" aria-expanded="false">${thumb}</button>
        <span role="status"></span><button class="retry-vote" hidden>重试</button>
      </div>
      <form hidden>
        <strong>哪里需要改进？（可多选）</strong>
        <div class="reasons"></div>
        <textarea aria-label="补充说明" placeholder="补充具体情况，选择其他时必填" maxlength="500" rows="2"></textarea>
        <label class="analysis-consent"><input type="checkbox" name="analysisConsent">允许 DeepSeek 分析本次反馈</label>
        <small>本机保存 30 天。勾选后，满 8 条点踩时会发送本次脱敏问答、原因、说明及检索摘要。请勿填写个人信息。已发送内容无法收回。</small>
        <div class="pku-mvp-actions"><button type="button">取消</button><button type="submit">提交反馈</button></div>
      </form>`;
    const up = toolbar.querySelector(".up");
    const down = toolbar.querySelector(".down");
    const status = toolbar.querySelector("[role=status]");
    const draft = toolbar.querySelector("form");
    const detail = draft.querySelector("textarea");
    const submit = draft.querySelector("[type=submit]");
    const choices = draft.querySelector(".reasons");
    for (const reason of ["页面不相关", "回答不准确", "回答不够详细", "信息已经过时", "链接或页面无法访问", "没有理解我的问题", "其他"]) {
      const label = document.createElement("label");
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.value = reason;
      label.append(checkbox, reason);
      choices.append(label);
    }
    const retry = toolbar.querySelector(".retry-vote");
    const key = Array.from(crypto.getRandomValues(new Uint8Array(16)),
      byte => byte.toString(16).padStart(2, "0")).join("");
    const sourceIds = (data.sources?.length ? data.sources : data.results || []).map(item => item.page_id);
    const selected = () => Array.from(choices.querySelectorAll(":checked"), item => item.value);
    let revision = 0;
    let vote = null;
    let pending = false;
    let failed = null;

    function render() {
      up.setAttribute("aria-pressed", String(vote === "helpful"));
      down.setAttribute("aria-pressed", String(vote === "not_helpful"));
      down.setAttribute("aria-expanded", String(!draft.hidden));
      up.setAttribute("aria-label", vote === "helpful" ? "撤销点赞" : "有帮助");
      down.setAttribute("aria-label", vote === "not_helpful" ? "撤销点踩" : "没有帮助");
      up.disabled = pending || vote === "not_helpful" || !draft.hidden;
      down.disabled = pending || vote === "helpful";
      retry.hidden = !failed || pending;
      draft.querySelectorAll("button, input, textarea").forEach(control => { control.disabled = pending; });
      const reasons = selected();
      detail.required = reasons.includes("其他");
      submit.disabled = pending || !reasons.length || (detail.required && !detail.value.trim());
    }

    function toggleDraft(open) {
      draft.hidden = !open;
      failed = null;
      status.textContent = "";
      if (!open) draft.reset();
      render();
      if (open) messages.scrollTop += Math.max(0, draft.getBoundingClientRect().bottom - messages.getBoundingClientRect().bottom + 10);
    }

    async function save(type) {
      if (pending) return;
      const payload = {operation: type ? "submit" : "undo", request_id: data.request_id,
        source_ids: sourceIds, feedback_key: key, revision};
      if (type) payload.feedback_type = type;
      if (type === "not_helpful") {
        Object.assign(payload, {reasons: selected(), detail: detail.value.trim(),
          deepseek_consent: draft.elements.analysisConsent.checked});
      }
      pending = true;
      status.textContent = type ? "提交中…" : "撤销中…";
      render();
      try {
        const result = await post("feedback", payload);
        if (!result?.ok || !Number.isInteger(result.revision) ||
            ![null, "helpful", "not_helpful"].includes(result.feedback_type)) throw new Error();
        revision = result.revision;
        vote = result.feedback_type;
        if (vote === type || vote) toggleDraft(false);
        if (vote !== type) status.textContent = "评价状态已更新，请核对";
        else if (!vote) status.textContent = "已撤销";
      } catch {
        failed = {type};
        status.textContent = "未确认保存，请重试";
      } finally {
        pending = false;
        render();
      }
    }

    up.addEventListener("click", () => save(vote ? null : "helpful"));
    down.addEventListener("click", () => vote ? save(null) : toggleDraft(draft.hidden));
    retry.addEventListener("click", () => save(failed.type));
    draft.querySelector("[type=button]").addEventListener("click", () => toggleDraft(false));
    draft.addEventListener("keydown", event => {
      if (event.key === "Escape" && !pending) {
        toggleDraft(false);
        down.focus();
      }
    });
    draft.addEventListener("input", () => {
      failed = null;
      status.textContent = "";
      render();
    });
    draft.addEventListener("submit", event => {
      event.preventDefault();
      if (!submit.disabled) save("not_helpful");
    });
    render();
    message.appendChild(toolbar);
  }

  function addResults(message, data) {
    (data.results || []).forEach((result) => {
      const card = document.createElement("div");
      card.className = "pku-mvp-card";
      const link = document.createElement("a");
      link.href = result.url; link.target = "_blank"; link.rel = "noopener"; link.textContent = result.title;
      const description = document.createElement("p");
      description.className = "pku-mvp-answer";
      description.textContent = result.response_text || result.content || "该页面与当前问题相关，请进入官网查看。";
      card.append(link, description);
      message.appendChild(card);
    });
  }

  const stages = {
    search: "正在检索图书馆页面…",
    select: "正在筛选相关来源…",
    live: "正在核对官网时间与公告…",
    generate: "正在整理回答…"
  };

  function release(request) {
    active = null;
    request.port?.disconnect();
    send.textContent = "发送";
    send.classList.remove("is-running");
  }

  function interrupt(request, reason) {
    if (active !== request) return;
    release(request);
    if (!request.preview) request.node.replaceChildren();
    const note = document.createElement("div");
    note.className = "pku-mvp-interruption";
    note.textContent = reason;
    const retry = document.createElement("button");
    retry.type = "button";
    retry.textContent = "重试";
    retry.addEventListener("click", () => {
      if (!active && request.node === messages.lastElementChild) {
        startQuery(request.payload, request.node);
      }
    });
    note.appendChild(retry);
    request.node.appendChild(note);
    retryButton = retry;
    scrollIfFollowing();
  }

  function finish(request, data) {
    if (!data || data.request_id !== request.id) {
      interrupt(request, "回答校验失败");
      return;
    }
    const node = request.node;
    if (data.answer_status === "answered") {
      addAnswer(node, data);
    } else if (data.answer_status === "no_evidence") {
      node.textContent = "现有资料不足以核实这个问题。请补充具体服务、身份或馆区。";
    } else if (data.clarification || !data.results?.length) {
      node.textContent = data.clarification || "暂未找到相关页面，请补充具体需求。";
    } else {
      node.textContent = data.fallback_used ? "综合回答暂不可用，以下是基础检索结果：" : "我找到这些页面：";
      addResults(node, data);
    }
    addFeedback(node, data);
    rememberTurn(data, request.payload.query, request.payload.identity);
    release(request);
    scrollIfFollowing();
  }

  function startQuery(payload, node) {
    const request = {payload, node, preview: "", port: null, id: null};
    active = request;
    retryButton = null;
    node.textContent = "正在连接…";
    send.textContent = "停止";
    send.classList.add("is-running");
    try {
      const port = chrome.runtime.connect({name: "pku-query"});
      request.port = port;
      port.onDisconnect.addListener(() => {
        const reason = chrome.runtime.lastError;
        if (active === request) interrupt(request, reason ? "扩展连接失败，请刷新网页。" : "连接中断");
      });
      port.onMessage.addListener(event => {
        if (active !== request) return;
        if (event.type === "start") request.id = event.request_id;
        if (event.request_id && event.request_id !== request.id) return;
        if (event.type === "progress" && !request.preview) {
          node.textContent = stages[event.stage] || "处理中…";
        } else if (event.type === "delta") {
          request.preview += event.text;
          node.textContent = request.preview;
        } else if (event.type === "done") {
          finish(request, event.result);
        } else if (event.type === "error" || event.type === "cancelled") {
          interrupt(request, event.message || "已停止生成");
        }
        scrollIfFollowing();
      });
      port.postMessage({action: "query", payload});
    } catch {
      interrupt(request, "请刷新网页后重试。");
    }
  }

  form.addEventListener("submit", event => {
    event.preventDefault();
    event.stopPropagation();
    if (active) {
      interrupt(active, "已停止生成");
      return;
    }
    const query = input.value.trim();
    if (!query) return;
    retryButton?.remove();
    following = true;
    addMessage(query, "user");
    input.value = "";
    fitInput();
    startQuery({query, identity: identity.value || null, history: turns.slice()}, addMessage("", "system"));
  });
})();
