"use strict";
document.documentElement.classList.add("js");
const $ = (id) => document.getElementById(id);
if ($("photo")) {
  let turn = 0;
  const image = $("photo"),
    zoom = $("size"),
    box = image.parentElement;
  function view() {
    image.className = "turn" + turn + " scale" + zoom.value;
    box.scrollTo((box.scrollWidth - box.clientWidth) / 2, (box.scrollHeight - box.clientHeight) / 2);
  }
  $("turn").onclick = () => {
    turn = (turn + 3) % 4;
    view();
  };
  $("reset").onclick = () => {
    turn = 0;
    zoom.value = 1;
    view();
  };
  zoom.oninput = view;
}
for (const trigger of document.querySelectorAll("[data-field]")) {
  trigger.onclick = () => {
    const field = $("entry").elements[trigger.dataset.field];
    field.value = trigger.dataset.value;
    field.focus();
    field.dispatchEvent(new Event("change", { bubbles: true }));
  };
}
for (const input of document.querySelectorAll('input[type="month"]')) {
  if (input.type === "text") input.title = "거래 월은 2026-11 형식입니다.";
}

if ($("receipt")) {
  const input = $("receipt"),
    drop = $("drop"),
    title = $("queue-title"),
    links = $("links"),
    send = $("read"),
    count = $("file-count");
  let selection = [],
    busy = false,
    stop = false;
  input.multiple = true;
  function choose(files) {
    selection = Array.from(files);
    send.disabled = !selection.length || selection.length > 25;
    count.textContent =
      selection.length > 25
        ? "한 번에 25개까지만 선택하세요."
        : selection.length
          ? selection.length +
            "개 선택 · " +
            (selection.reduce((n, f) => n + f.size, 0) / 1048576).toFixed(1) +
            " MiB"
          : "파일을 여기에 놓거나 선택하세요.";
  }
  choose([]);
  input.required = false;
  input.onchange = () => choose(input.files);
  for (const type of ["dragover", "dragenter", "dragleave", "drop"]) {
    drop.addEventListener(type, (e) => {
      e.preventDefault();
      if (busy) return;
      drop.classList.toggle("over", type === "dragover" || type === "dragenter");
      if (type === "drop") choose(e.dataTransfer.files);
    });
  }
  $("stop").onclick = () => {
    stop = true;
    $("stop").disabled = true;
  };
  window.addEventListener("beforeunload", (e) => {
    if (busy) {
      e.preventDefault();
      e.returnValue = true;
    }
  });
  function anchor(text, target, css) {
    const a = document.createElement("a");
    a.href = target;
    a.textContent = text;
    a.className = css;
    return a;
  }
  $("upload").onsubmit = async (e) => {
    e.preventDefault();
    if (busy || send.disabled) return;
    const items = $("items"),
      progress = $("progress");
    items.replaceChildren();
    links.replaceChildren();
    $("queue").hidden = false;
    busy = send.disabled = input.disabled = true;
    $("stop").hidden = $("stop").disabled = stop = false;
    progress.max = selection.length;
    progress.value = 0;
    let created = 0,
      existing = 0,
      failed = 0,
      first;
    const retry = [];
    const batch = selection;
    for (const file of batch) {
      if (stop) {
        retry.push(file);
        continue;
      }
      title.textContent = `문자 인식 중 · ${progress.value + 1} / ${batch.length}`;
      const li = document.createElement("li");
      li.textContent = file.name + " · ";
      items.append(li);
      try {
        if (!file.size || file.size > 10485760) throw Error("파일 크기를 확인하세요.");
        const data = new FormData();
        data.append("receipt", file);
        const response = await fetch("/intake", { method: "POST", body: data });
        if (!response.headers.get("Content-Type")?.includes("application/json"))
          throw Error("서버를 확인하고 다시 시도하세요.");
        const result = await response.json();
        if (!response.ok) throw Error(result.error || "등록하지 못했습니다.");
        created += result.created;
        existing += result.ids.length - result.created;
        first ??= result.ids[0];
        li.append(
          document.createTextNode(
            "새로 등록 " + result.created + "건 · 기존 " + (result.ids.length - result.created) + "건  ",
          ),
        );
        for (const rid of result.ids) li.append(anchor("#" + rid, "/receipt/" + rid, "ref"), " ");
      } catch (err) {
        retry.push(file);
        failed++;
        li.classList.add("error");
        li.append(err.message);
      }
      progress.value++;
    }
    busy = false;
    input.disabled = false;
    input.value = "";
    $("stop").hidden = true;
    choose(retry);
    if (first && batch.length === 1 && created === 1 && existing === 0 && !failed) {
      window.location.assign("/receipt/" + first);
      return;
    }
    title.textContent =
      `새 영수증 ${created}건 · 기존 ${existing}건 · 실패 ${failed}파일` + (stop ? " · 중지됨" : "");
    if (retry.length) count.textContent = "미처리 " + retry.length + "개 · 다시 시도 가능";
    if (first)
      links.append(
        anchor("대기 목록에서 검토", "/?state=open", "btn"),
        anchor("목록 새로고침", "/", "btn border"),
      );
    else links.append(anchor("목록 새로고침", "/", "btn border"));
  };
}

if ($("backup-form")) {
  const f = $("backup-form"),
    secret = f.elements.password,
    check = f.elements.again;
  const validate = () =>
    check.setCustomValidity(check.value === secret.value ? "" : "두 암호가 다릅니다.");
  secret.oninput = check.oninput = validate;
  f.onsubmit = () => {
    setTimeout(() => {
      f.reset();
      validate();
    }, 500);
  };
}
if ($("print")) $("print").onclick = () => window.print();
for (const trigger of document.querySelectorAll("[data-collapsible]")) {
  const target = $(trigger.getAttribute("aria-controls"));
  const set = (open) => {
    target.classList.toggle("folded", !open);
    trigger.setAttribute("aria-expanded", String(open));
  };
  set(false);
  trigger.onclick = () => set(trigger.getAttribute("aria-expanded") !== "true");
}
