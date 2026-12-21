const input = document.querySelector("input");
const results = document.querySelector("section");
const notice = document.querySelector("#status");
document.title = catalog.name;
document.querySelector("h1").textContent = catalog.name;
document.body.classList.toggle("popup", location.protocol === "chrome-extension:");

function display() {
  const query = input.value.trim();
  const pages = query ? rank(catalog.pages, query) : catalog.pages.slice(0, 3);
  notice.textContent = !query ? "常用入口" : pages.length ? "相关页面" : "没有找到合适的入口，请换个关键词。";
  results.replaceChildren();
  for (const page of pages) {
    const card = document.createElement("article");
    const link = document.createElement("a");
    link.textContent = page.title + " ↗";
    link.href = page.url;
    link.target = "_blank";
    link.rel = "noreferrer noopener";
    const content = document.createElement("p");
    content.textContent = page.mode === "answer" ? page.evidence : page.summary;
    const hint = document.createElement("small");
    hint.textContent = {live: "时间和状态请在官网核实", personal: "请在官方系统登录后查看个人信息",
      guide: "服务入口", answer: "根据已收录资料整理，请以官网为准"}[page.mode];
    card.append(link, content, hint);
    results.append(card);
  }
}

for (const page of catalog.pages.slice(0, 4)) {
  const button = document.createElement("button");
  button.textContent = page.tasks[0] || page.title;
  button.addEventListener("click", () => {
    input.value = button.textContent;
    display();
  });
  document.querySelector("nav").append(button);
}
document.querySelector("form").addEventListener("submit", event => {
  event.preventDefault();
  display();
});
input.addEventListener("input", display);
display();
