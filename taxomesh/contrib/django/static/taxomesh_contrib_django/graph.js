// The graph page of the taxomesh admin: it opens and closes branches, and it moves entries by drag
// and drop. After each move it reads the graph again, so the page shows what the store holds.
(() => {
  "use strict";

  const graph = document.getElementById("taxomesh-graph");
  if (!graph) return;
  const errorBox = document.getElementById("taxomesh-graph-error");
  let dragged = null; // the entry that the user drags

  document.getElementById("taxomesh-sort-select").addEventListener("change", (event) => event.target.form.submit());

  // A node holds an entry and, when the entry has a toggle, its panel: the children of a category
  // or the relations of an item.
  const nodeOf = (element) => element.closest(".taxomesh-node");
  const panelOf = (node) => node.children[1];
  const rootsOf = (page) => page.querySelector("#taxomesh-graph > .taxomesh-children");

  function showError(text) {
    errorBox.textContent = text;
    errorBox.hidden = !text;
  }

  // Return the text of an answer, or throw the error that a refusal gives.
  async function request(url, options) {
    const response = await fetch(url, options);
    if (response.ok) return response.text();
    const body = await response.json().catch(() => ({}));
    throw new Error(body.error || "Server error");
  }

  // ---- Branches ----

  // Show or hide the panel of a node. The children of a category load when it first opens.
  async function setOpen(node, open) {
    const toggle = node.querySelector(".taxomesh-toggle");
    const panel = panelOf(node);
    if (open && panel.dataset.url) {
      toggle.disabled = true;
      try {
        panel.innerHTML = await request(panel.dataset.url);
        delete panel.dataset.url;
      } finally {
        toggle.disabled = false;
      }
    }
    panel.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
  }

  // The path of a node: the identifiers from a root category down to it. The page can show a
  // category in several places, and a path names one of them.
  function pathOf(node) {
    const ids = [];
    for (let current = node; current; current = nodeOf(current.parentElement)) {
      ids.unshift(current.firstElementChild.dataset.id);
    }
    return ids.join("/");
  }

  // Open each node under `container` whose path is in `paths`, and then the nodes below it.
  function reopen(container, paths) {
    const nodes = [...container.querySelectorAll(":scope > .taxomesh-node")];
    return Promise.all(
      nodes
        .filter((node) => panelOf(node) && paths.has(pathOf(node)))
        .map(async (node) => {
          await setOpen(node, true);
          await reopen(panelOf(node), paths);
        }),
    );
  }

  // Read the page again, open the branches that are open now, and then show the result.
  async function refresh() {
    const open = graph.querySelectorAll('.taxomesh-toggle[aria-expanded="true"]');
    const paths = new Set([...open].map((toggle) => pathOf(nodeOf(toggle))));
    const page = new DOMParser().parseFromString(await request(window.location.href), "text/html");
    const roots = rootsOf(page);
    if (!roots) return window.location.reload(); // the answer is another page, such as the login
    await reopen(roots, paths);
    rootsOf(document).replaceWith(roots);
  }

  graph.addEventListener("click", (event) => {
    const toggle = event.target.closest(".taxomesh-toggle");
    if (!toggle) return;
    const open = toggle.getAttribute("aria-expanded") !== "true";
    setOpen(nodeOf(toggle), open).catch((error) => showError("Loading failed: " + error.message));
  });

  // ---- Drag and drop ----

  // Send a move or a reorder. Then read the graph again, or say what failed and change no row.
  async function store(prefix, url, body) {
    graph.setAttribute("aria-busy", "true");
    showError("");
    try {
      await request(url, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRFToken": graph.dataset.csrfToken },
        body: JSON.stringify(body),
      }).catch((error) => {
        // The answer to a move that would make a cycle says what it is.
        throw new Error(error.message.startsWith("Cycle detected") ? error.message : prefix + error.message);
      });
      await refresh().catch((error) => {
        throw new Error("Loading failed: " + error.message);
      });
    } catch (error) {
      showError(error.message);
    } finally {
      graph.removeAttribute("aria-busy");
    }
  }

  // Where a drop on `entry` puts the dragged entry: "into" a category, or "above" or "below" an
  // entry of its own kind. An item goes into a category that it is not in. A category does not go
  // under itself. Any other drop has no place.
  function placeOn(entry, event) {
    if (nodeOf(dragged).contains(entry)) return null;
    if (entry.dataset.kind !== dragged.dataset.kind) {
      const intoAnotherCategory = dragged.dataset.kind === "item" && entry.dataset.id !== dragged.dataset.parentId;
      return intoAnotherCategory ? "into" : null;
    }
    const box = entry.getBoundingClientRect();
    return event.clientY < box.top + box.height / 2 ? "above" : "below";
  }

  function markDrop(entry, place) {
    graph.querySelector("[data-drop]")?.removeAttribute("data-drop");
    if (place) entry.dataset.drop = place;
  }

  function drop(entry, place) {
    const { kind, id, parentId } = dragged.dataset;
    const move = (toParentId, beforeId) =>
      store("Move failed: ", graph.dataset.moveUrl, {
        kind,
        id,
        from_parent_id: parentId,
        to_parent_id: toParentId,
        before_id: beforeId,
      });
    if (place === "into") return move(entry.dataset.id, null);

    // The entries of this kind beside the target, in their order, and the same without the dragged one.
    const selector = `:scope > .taxomesh-node > .taxomesh-entry[data-kind="${kind}"]`;
    const shown = [...nodeOf(entry).parentElement.querySelectorAll(selector)].map((sibling) => sibling.dataset.id);
    const others = shown.filter((siblingId) => siblingId !== id);
    const index = others.indexOf(entry.dataset.id) + (place === "below" ? 1 : 0);
    if (entry.dataset.parentId !== parentId) return move(entry.dataset.parentId, others[index] ?? null);

    others.splice(index, 0, id);
    if (others.join() === shown.join()) return null; // the drop changes no order
    return store("Reorder failed: ", graph.dataset.reorderUrl, { kind, parent_id: parentId, ordered_ids: others });
  }

  graph.addEventListener("dragstart", (event) => {
    // A drag that does not start at a handle, such as that of a link, is not a drag of an entry.
    if (!(event.target instanceof Element) || !event.target.matches(".taxomesh-drag-handle")) return;
    if (graph.hasAttribute("aria-busy")) {
      event.preventDefault();
      return;
    }
    dragged = event.target.closest(".taxomesh-entry");
    dragged.classList.add("taxomesh-dragged");
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", dragged.dataset.id);
    event.dataTransfer.setDragImage(dragged, 0, 0);
  });

  graph.addEventListener("dragover", (event) => {
    const entry = dragged && event.target.closest(".taxomesh-entry");
    const place = entry ? placeOn(entry, event) : null;
    markDrop(entry, place);
    if (place) event.preventDefault(); // the entry takes the drop
  });

  graph.addEventListener("drop", (event) => {
    const entry = dragged && event.target.closest(".taxomesh-entry");
    const place = entry ? placeOn(entry, event) : null;
    if (!place) return;
    event.preventDefault();
    drop(entry, place);
  });

  graph.addEventListener("dragend", () => {
    markDrop(null, null);
    dragged?.classList.remove("taxomesh-dragged");
    dragged = null;
  });
})();
