function setupLibraryWallpaper(root, panel, launcher, themeButton) {
  const settings = root.querySelector("#wallpaper");
  const notice = settings.querySelector("[role=status]");
  const picker = settings.querySelector("[type=file]");
  const choose = settings.querySelector(".choose");
  const reset = settings.querySelector(".reset");
  const removeImage = settings.querySelector(".remove");
  const sliders = settings.querySelectorAll("[type=range]");
  const defaultEffects = {wallpaperBlur: 8, wallpaperMask: 60};
  const defaults = {launcherImage: "", ...defaultEffects};
  const state = {...defaults};
  let revision = 0;

  function showSettings(open) {
    settings.hidden = !open;
    themeButton.setAttribute("aria-expanded", String(open));
  }
  themeButton.addEventListener("click", () => showSettings(settings.hidden));
  root.addEventListener("click", event => {
    if (!settings.contains(event.target) && !themeButton.contains(event.target)) showSettings(false);
  });
  root.addEventListener("keydown", event => {
    if (!settings.hidden && event.key === "Escape") {
      showSettings(false);
      themeButton.focus();
    }
  });

  function preview(slider) {
    const blur = slider.name === "wallpaperBlur";
    const value = slider.value + (blur ? "px" : "%");
    slider.nextElementSibling.textContent = value;
    panel.style.setProperty(blur ? "--blur" : "--mask", value);
  }

  function render(changes) {
    Object.assign(state, changes);
    if ("launcherImage" in changes) {
      const valid = /^data:image\/[a-z0-9.+-]+;base64,[a-z0-9+/=]+$/i.test(state.launcherImage);
      const background = valid ? 'url("' + state.launcherImage + '")' : "";
      launcher.style.backgroundImage = background;
      launcher.classList.toggle("has-image", valid);
      removeImage.hidden = !valid;
      panel.classList.toggle("has-image", valid);
      panel.style.setProperty("--wallpaper", background);
    }
    for (const slider of sliders) {
      if (slider.name in changes) {
        slider.value = state[slider.name];
        preview(slider);
      }
      slider.disabled = !panel.classList.contains("has-image");
    }
  }

  async function restore() {
    const snapshot = revision;
    try {
      const saved = await chrome.storage.local.get(defaults);
      if (revision === snapshot) render(saved);
      else await restore();
    } catch {
      notice.textContent = "读取壁纸失败，请刷新网页。";
    }
  }
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area !== "local") return;
    const update = {};
    for (const key of Object.keys(defaults)) {
      if (key in changes) update[key] = changes[key].newValue ?? defaults[key];
    }
    if (Object.keys(update).length) {
      revision++;
      render(update);
    }
  });
  render(defaults);
  restore();

  async function save(update) {
    notice.textContent = "";
    try {
      await chrome.storage.local.set(update);
    } catch {
      render(state);
      notice.textContent = "未能保存，请检查浏览器存储空间或刷新重试。";
      await restore();
    }
  }

  for (const slider of sliders) {
    slider.addEventListener("input", () => preview(slider));
    slider.addEventListener("change", () => save({[slider.name]: Number(slider.value)}));
  }
  reset.addEventListener("click", () => save(defaultEffects));
  removeImage.addEventListener("click", () => save(defaults));
  choose.addEventListener("click", () => picker.click());
  picker.addEventListener("change", async () => {
    const file = picker.files[0];
    picker.value = "";
    if (!file) return;
    if (!/^image\/(jpeg|png|webp|gif|avif)$/i.test(file.type) || file.size > 12 * 1024 * 1024) {
      notice.textContent = "请选择 12 MB 以内的 JPG、PNG、WebP、GIF 或 AVIF 图片。";
      return;
    }
    choose.disabled = reset.disabled = removeImage.disabled = true;
    notice.textContent = "正在处理图片…";
    let bitmap;
    try {
      bitmap = await createImageBitmap(file);
      const side = Math.min(bitmap.width, bitmap.height);
      const canvas = document.createElement("canvas");
      canvas.width = canvas.height = Math.min(1200, side);
      const context = canvas.getContext("2d");
      context.imageSmoothingQuality = "high";
      context.drawImage(bitmap, (bitmap.width - side) / 2, (bitmap.height - side) / 2,
        side, side, 0, 0, canvas.width, canvas.height);
      const image = canvas.toDataURL("image/webp", 0.84);
      if (!image.startsWith("data:image/")) throw new Error();
      await save({launcherImage: image});
    } catch {
      notice.textContent = "无法读取这张图片，请换一张重试。";
    } finally {
      bitmap?.close();
      choose.disabled = reset.disabled = removeImage.disabled = false;
    }
  });
}
