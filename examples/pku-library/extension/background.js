chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.id !== chrome.runtime.id || !["query", "feedback"].includes(message?.action)) return;
  const feedback = message.action === "feedback";
  fetch("http://127.0.0.1:18765/api/" + (feedback ? "feedback/round" : "query"), {
    signal: feedback ? AbortSignal.timeout(8000) : undefined,
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(message.payload)
  }).then(async response => {
    const data = await response.json();
    reply(response.ok ? {data} : {error: data.error?.message || "后端返回 HTTP " + response.status});
  }).catch(() => reply({error: "无法读取本地服务响应，请检查 127.0.0.1:18765/api/health。"}));
  return true;
});

async function readQueryStream(payload, signal, emit) {
  const response = await fetch("http://127.0.0.1:18765/api/query/stream", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(payload),
    signal
  });
  if (!response.ok) {
    if (response.status === 404) throw new Error("请重新启动新版图书馆后端。");
    const data = await response.json();
    throw new Error(data.error?.message || "后端返回 HTTP " + response.status);
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let pending = "";
  let id;
  let expected = 1;
  try {
    while (!signal.aborted) {
      const {done, value} = await reader.read();
      if (done) throw new Error("连接已中断，请重试。");
      pending += value;
      let newline;
      while ((newline = pending.indexOf("\n")) >= 0) {
        const event = JSON.parse(pending.slice(0, newline));
        pending = pending.slice(newline + 1);
        if (expected === 1 && event.type === "start") id = event.request_id;
        if (!id || event.request_id !== id || event.seq !== expected++) {
          throw new Error("回答顺序异常，请重试。");
        }
        if (signal.aborted) return;
        emit(event);
        if (["done", "error", "cancelled"].includes(event.type)) return;
      }
    }
  } finally {
    reader.cancel().catch(() => {});
  }
}

chrome.runtime.onConnect.addListener(port => {
  if (port.name !== "pku-query" || port.sender?.id !== chrome.runtime.id) return;
  const controller = new AbortController();
  let started = false;
  port.onDisconnect.addListener(() => controller.abort());
  port.onMessage.addListener(message => {
    if (message.action === "cancel") {
      controller.abort();
      return;
    }
    if (message.action !== "query" || started) return;
    started = true;
    readQueryStream(message.payload, controller.signal, event => port.postMessage(event))
      .catch(error => {
        if (controller.signal.aborted) return;
        const message = error instanceof TypeError ? "后端连接中断，请检查本机服务后重试。" : error.message;
        port.postMessage({type: "error", message});
      });
  });
});
