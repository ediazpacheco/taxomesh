// The JSON editor of the taxomesh admin. Where the page has the Ace library, each JSON text area
// becomes an Ace editor. Where it has not, the page edits the text area.
document.addEventListener("DOMContentLoaded", () => {
  "use strict";

  if (!window.ace) return;

  function startEditor(textarea) {
    const container = document.createElement("div");
    container.className = "taxomesh-json-editor";
    container.style.height = textarea.dataset.height;
    textarea.after(container);
    textarea.hidden = true;

    window.ace.config.set("basePath", textarea.dataset.aceBasePath);
    const editor = window.ace.edit(container, {
      mode: "ace/mode/json",
      theme: "ace/theme/tomorrow",
      useWorker: true,
      showPrintMargin: false,
    });
    editor.setValue(textarea.value || "{}", -1);

    // The form submits the text area. An empty editor submits an empty object.
    editor.session.on("change", () => {
      textarea.value = editor.getValue().trim() ? editor.getValue() : "{}";
    });
    textarea.form.addEventListener("submit", (event) => {
      if (editor.session.getAnnotations().some((annotation) => annotation.type === "error")) {
        event.preventDefault();
        window.alert("Metadata is not valid JSON. Correct it, then save.");
      }
    });
  }

  document.querySelectorAll("textarea[data-ace-base-path]").forEach(startEditor);
});
