(function () {
  "use strict";

  var root = document.getElementById("knowledge-graph");
  if (!root) return;

  var canvas = document.getElementById("graph-canvas");
  var summary = document.getElementById("graph-summary");
  var errorMessage = document.getElementById("graph-error");
  var liveRegion = document.getElementById("graph-live");
  var searchInput = document.getElementById("graph-search");
  var searchCount = document.getElementById("graph-search-count");
  var pageList = document.getElementById("graph-page-list");
  var browseDetails = root.querySelector(".graph-browse");
  var selection = document.getElementById("graph-selection");
  var selectionEmpty = document.getElementById("graph-selection-empty");
  var selectedTitle = document.getElementById("graph-selected-title");
  var selectedLink = document.getElementById("graph-open-note");
  var selectedOutgoing = document.getElementById("graph-selected-outgoing");
  var selectedIncoming = document.getElementById("graph-selected-incoming");
  var connections = document.getElementById("graph-connections");
  var fitButton = document.getElementById("graph-fit");
  var zoomOutButton = document.getElementById("graph-zoom-out");
  var zoomInButton = document.getElementById("graph-zoom-in");
  var pageItems = Array.prototype.slice.call(
    document.querySelectorAll("#graph-page-list [data-graph-page]")
  );
  var reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var controls = [fitButton, zoomOutButton, zoomInButton];
  var graphData = null;
  var nodesById = new Map();
  var cy = null;
  var selectedId = null;
  var baseCanvasLabel = "Interactive map of public notes";

  function cssValue(name, fallback) {
    var value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return value || fallback;
  }

  function graphColors() {
    return {
      background: cssValue("--graph-canvas", cssValue("--theme", "#ffffff")),
      edge: cssValue("--graph-edge", "#8da2b5"),
      accent: cssValue("--graph-accent", "#2563b8"),
      node: cssValue("--graph-node", "#587793"),
      text: cssValue("--primary", "#1e1e1e")
    };
  }

  function graphStyles() {
    var colors = graphColors();

    return [
      {
        selector: "node",
        style: {
          "background-color": colors.node,
          "border-color": colors.background,
          "border-width": 2,
          "width": "mapData(degree, 0, 24, 18, 44)",
          "height": "mapData(degree, 0, 24, 18, 44)",
          "label": "",
          "color": colors.text,
          "font-family": "system-ui, -apple-system, sans-serif",
          "font-size": 11,
          "font-weight": 600,
          "text-valign": "bottom",
          "text-halign": "center",
          "text-margin-y": 5,
          "text-wrap": "wrap",
          "text-max-width": "115px",
          "text-background-color": colors.background,
          "text-background-opacity": 0.86,
          "text-background-padding": "2px"
        }
      },
      {
        selector: "node.hub",
        style: {
          "label": "data(title)",
          "min-zoomed-font-size": 8
        }
      },
      {
        selector: "node.show-label",
        style: {
          "label": "data(title)",
          "z-index": 20
        }
      },
      {
        selector: "edge",
        style: {
          "width": "mapData(references, 1, 8, 1.2, 3.2)",
          "line-color": colors.edge,
          "line-cap": "round",
          "opacity": 0.45,
          "curve-style": "bezier"
        }
      },
      {
        selector: "edge.neighbour",
        style: {
          "line-color": colors.accent,
          "width": "mapData(references, 1, 8, 1.8, 4)",
          "opacity": 0.85
        }
      },
      {
        selector: ".dimmed",
        style: {
          "opacity": 0.14
        }
      },
      {
        selector: "node:selected",
        style: {
          "background-color": colors.accent,
          "border-color": colors.background,
          "border-width": 4,
          "color": colors.text,
          "font-size": 14,
          "font-weight": 700,
          "label": "data(title)",
          "min-zoomed-font-size": 0,
          "z-index": 100
        }
      }
    ];
  }

  function normalize(value) {
    return value
      .normalize("NFKD")
      .replace(/[\u0300-\u036f]/g, "")
      .toLocaleLowerCase();
  }

  function filterPageList() {
    var query = normalize(searchInput.value.trim());
    var matches = 0;

    pageItems.forEach(function (item) {
      var title = normalize(item.textContent);
      var matchesQuery = !query || title.indexOf(query) !== -1;
      item.hidden = !matchesQuery;
      if (matchesQuery) matches += 1;
    });

    searchCount.textContent = query
      ? matches + " of " + pageItems.length + " pages"
      : pageItems.length + " pages";

    if (query) browseDetails.open = true;
  }

  function fitElements(elements, padding) {
    if (!cy || elements.empty()) return;
    cy.stop();
    if (reduceMotion) {
      cy.fit(elements, padding);
      return;
    }
    cy.animate({
      fit: { eles: elements, padding: padding },
      duration: 260
    });
  }

  function makeConnectionGroup(title, edges, endpointKey) {
    if (!edges.length) return null;

    var section = document.createElement("section");
    var heading = document.createElement("h3");
    var list = document.createElement("ul");
    heading.textContent = title;

    edges.sort(function (left, right) {
      return nodesById.get(left[endpointKey]).title.localeCompare(
        nodesById.get(right[endpointKey]).title
      );
    });

    edges.forEach(function (edge) {
      var other = nodesById.get(edge[endpointKey]);
      var item = document.createElement("li");
      var button = document.createElement("button");
      var count = document.createElement("span");
      var referenceLabel = edge.references === 1 ? "reference" : "references";

      button.type = "button";
      button.className = "graph-connection";
      button.dataset.nodeId = other.id;
      button.title = "Show " + other.title + " on the graph";
      button.appendChild(document.createTextNode(other.title));

      count.className = "graph-connection__count";
      count.textContent = "(" + edge.references + ")";
      count.setAttribute("aria-label", edge.references + " " + referenceLabel);
      button.appendChild(count);

      item.appendChild(button);
      list.appendChild(item);
    });

    section.appendChild(heading);
    section.appendChild(list);
    return section;
  }

  function renderSelection(id) {
    var node = nodesById.get(id);
    var outgoingEdges = graphData.edges.filter(function (edge) {
      return edge.source === id;
    });
    var incomingEdges = graphData.edges.filter(function (edge) {
      return edge.target === id;
    });

    selectedTitle.textContent = node.title;
    selectedLink.href = node.url;
    selectedLink.setAttribute("aria-label", "Open " + node.title);
    selectedOutgoing.textContent = String(node.outgoing);
    selectedIncoming.textContent = String(node.incoming);
    connections.replaceChildren();

    var outgoingGroup = makeConnectionGroup("Links to", outgoingEdges, "target");
    var incomingGroup = makeConnectionGroup("Linked from", incomingEdges, "source");
    if (outgoingGroup) connections.appendChild(outgoingGroup);
    if (incomingGroup) connections.appendChild(incomingGroup);

    if (!outgoingGroup && !incomingGroup) {
      var empty = document.createElement("p");
      empty.className = "graph-selection-empty";
      empty.textContent = "No linked pages yet.";
      connections.appendChild(empty);
    }

    selection.hidden = false;
    selectionEmpty.hidden = true;
  }

  function selectNode(id, options) {
    if (!cy || !nodesById.has(id)) return;
    options = options || {};
    selectedId = id;

    var node = cy.getElementById(id);
    var neighbourhood = node.closedNeighborhood();

    cy.elements().unselect();
    node.select();
    cy.elements().removeClass("dimmed neighbour show-label");
    cy.elements().not(neighbourhood).addClass("dimmed");
    cy.elements().intersection(neighbourhood).addClass("neighbour");

    renderSelection(id);
    canvas.setAttribute(
      "aria-label",
      baseCanvasLabel + ". Selected: " + nodesById.get(id).title + "."
    );

    if (options.focus !== false) fitElements(neighbourhood, 70);
    if (options.announce !== false) {
      liveRegion.textContent =
        "Selected " +
        nodesById.get(id).title +
        " with " +
        node.data("degree") +
        " direct connections.";
    }
  }

  function clearSelection(announce) {
    selectedId = null;
    if (cy) {
      cy.elements().unselect();
      cy.elements().removeClass("dimmed neighbour show-label");
    }
    selection.hidden = true;
    selectionEmpty.hidden = false;
    connections.replaceChildren();
    canvas.setAttribute("aria-label", baseCanvasLabel);
    if (announce) liveRegion.textContent = "Selection cleared.";
  }

  function fitAll() {
    if (!cy) return;
    clearSelection(false);
    fitElements(cy.elements(), 38);
    liveRegion.textContent = "Showing all graph nodes.";
  }

  function zoomBy(factor) {
    if (!cy) return;
    cy.stop();
    var level = Math.max(cy.minZoom(), Math.min(cy.maxZoom(), cy.zoom() * factor));
    cy.zoom({
      level: level,
      renderedPosition: {
        x: canvas.clientWidth / 2,
        y: canvas.clientHeight / 2
      }
    });
  }

  function enableControls() {
    controls.forEach(function (control) {
      control.disabled = false;
    });
  }

  function showError(error) {
    console.error("Could not initialise the graph", error);
    summary.textContent = "Graph unavailable";
    errorMessage.hidden = false;
    errorMessage.textContent =
      "The interactive graph could not be loaded. Open Browse all pages to browse the notes instead.";
  }

  function bindStaticControls() {
    searchInput.addEventListener("input", filterPageList);

    searchInput.addEventListener("keydown", function (event) {
      if (event.key === "Enter") {
        var firstMatch = pageItems.find(function (item) {
          return !item.hidden;
        });
        var firstLink = firstMatch && firstMatch.querySelector("a");
        if (firstLink) {
          event.preventDefault();
          firstLink.click();
        }
      } else if (event.key === "Escape" && searchInput.value) {
        searchInput.value = "";
        filterPageList();
      }
    });

    pageList.addEventListener("click", function (event) {
      var link = event.target.closest ? event.target.closest("a") : null;
      var item = link ? link.closest("[data-graph-page]") : null;
      if (!item || !cy || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) {
        return;
      }
      event.preventDefault();
      selectNode(item.dataset.nodeId);
      browseDetails.open = false;
    });

    connections.addEventListener("click", function (event) {
      var button = event.target.closest
        ? event.target.closest("button[data-node-id]")
        : null;
      if (button) selectNode(button.dataset.nodeId);
    });
  }

  function bindGraphControls() {
    fitButton.addEventListener("click", fitAll);
    zoomOutButton.addEventListener("click", function () {
      zoomBy(0.8);
    });
    zoomInButton.addEventListener("click", function () {
      zoomBy(1.25);
    });

    canvas.addEventListener("keydown", function (event) {
      if (event.key === "+" || event.key === "=") {
        event.preventDefault();
        zoomBy(1.25);
      } else if (event.key === "-") {
        event.preventDefault();
        zoomBy(0.8);
      } else if (event.key === "0") {
        event.preventDefault();
        fitAll();
      } else if (event.key === "Escape" && selectedId) {
        clearSelection(true);
      }
    });

    cy.on("tap", "node", function (event) {
      selectNode(event.target.id());
    });
    cy.on("tap", function (event) {
      if (event.target === cy) clearSelection(true);
    });
    cy.on("mouseover", "node", function (event) {
      event.target.addClass("show-label");
      canvas.style.cursor = "pointer";
    });
    cy.on("mouseout", "node", function (event) {
      event.target.removeClass("show-label");
      canvas.style.cursor = "grab";
    });

    var themeObserver = new MutationObserver(function () {
      if (!cy) return;
      cy.style().fromJson(graphStyles()).update();
    });
    themeObserver.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-theme"]
    });

    if ("ResizeObserver" in window) {
      var resizeObserver = new ResizeObserver(function () {
        cy.resize();
      });
      resizeObserver.observe(canvas);
    } else {
      window.addEventListener("resize", function () {
        cy.resize();
      });
    }
  }

  async function initialiseGraph() {
    if (!window.cytoscape) throw new Error("The graph renderer did not load.");
    if (!root.dataset.graphSrc) throw new Error("The graph data URL is missing.");

    var response = await fetch(root.dataset.graphSrc);
    if (!response.ok) throw new Error("Graph data returned HTTP " + response.status + ".");
    graphData = await response.json();

    if (
      graphData.version !== 1 ||
      !Array.isArray(graphData.nodes) ||
      !Array.isArray(graphData.edges)
    ) {
      throw new Error("The graph data has an unsupported format.");
    }

    var elements = [];
    graphData.nodes.forEach(function (node) {
      nodesById.set(node.id, node);
      var degree = node.incoming + node.outgoing;
      elements.push({
        group: "nodes",
        data: {
          id: node.id,
          title: node.title,
          url: node.url,
          incoming: node.incoming,
          outgoing: node.outgoing,
          degree: degree
        },
        classes: degree >= 10 ? "hub" : ""
      });
    });

    graphData.edges.forEach(function (edge, index) {
      if (!nodesById.has(edge.source) || !nodesById.has(edge.target)) {
        throw new Error("The graph contains a link to a missing page.");
      }
      elements.push({
        group: "edges",
        data: {
          id: "graph-edge-" + index,
          source: edge.source,
          target: edge.target,
          references: edge.references
        }
      });
    });

    cy = window.cytoscape({
      container: canvas,
      elements: elements,
      style: graphStyles(),
      layout: {
        name: "cose",
        animate: false,
        randomize: false,
        fit: true,
        padding: 38,
        idealEdgeLength: 90,
        nodeRepulsion: 8500,
        gravity: 0.22,
        numIter: 1000,
        componentSpacing: 68,
        nodeOverlap: 12
      },
      minZoom: 0.15,
      maxZoom: 3,
      autoungrabify: true,
      boxSelectionEnabled: false
    });

    bindGraphControls();
    enableControls();
    canvas.style.cursor = "grab";
    window.requestAnimationFrame(function () {
      cy.resize();
    });
  }

  bindStaticControls();
  initialiseGraph().catch(showError);
})();
