const DISTANCE_THRESHOLDS = {
  COSMIC_VIEW: 900,
  BRANCH_VIEW: 500,
  AGENCY_VIEW: 250,
  OFFICE_VIEW: 120,
  POSITION_VIEW: 60,
};

// No tier opens nodes by itself (since 2026-10-21). `autoExpand` used to be
// on from Agency View down: for four seconds after any selection,
// `ensureLodCoverage` opened every unexpanded node within the tier's
// `autoExpandDistance` of it, ten a frame, so clicking the Executive Branch
// only to read its panel loaded 123 nodes under 15 parents, the Judicial
// and Legislative branches' among them, and the density cap then folded the
// pile into clusters. A node opens only when a reader asks: the Expand
// buttons, the children list, a click on a folded group, search, a link.
const LEVELS = [
  {
    level: 0,
    label: "Cosmic View",
    maxDepth: 1,
    showHierarchyEdges: true,
    showRelationshipEdges: false,
    showHalos: true,
    clusterHiddenDescendants: false,
    clusterPositionsOnly: false,
    pickRadius: 24,
    nodeScale: 0.2,
    tileSize: 120,
    nodesPerTile: 1,
    autoExpand: false,
    autoExpandDistance: 0,
    visibleNodeBudget: 1200,
  },
  {
    level: 1,
    label: "Branch View",
    maxDepth: 2,
    showHierarchyEdges: true,
    showRelationshipEdges: false,
    showHalos: false,
    clusterHiddenDescendants: true,
    clusterPositionsOnly: false,
    pickRadius: 22,
    nodeScale: 0.34,
    tileSize: 110,
    nodesPerTile: 2,
    autoExpand: false,
    autoExpandDistance: 260,
    visibleNodeBudget: 3000,
  },
  {
    level: 2,
    label: "Agency View",
    maxDepth: 3,
    showHierarchyEdges: true,
    showRelationshipEdges: false,
    showHalos: false,
    clusterHiddenDescendants: true,
    clusterPositionsOnly: false,
    pickRadius: 20,
    nodeScale: 0.5,
    tileSize: 100,
    nodesPerTile: 3,
    autoExpand: false,
    autoExpandDistance: 220,
    visibleNodeBudget: 8000,
  },
  {
    level: 3,
    label: "Office View",
    maxDepth: 4,
    showHierarchyEdges: true,
    showRelationshipEdges: true,
    showHalos: false,
    clusterHiddenDescendants: true,
    clusterPositionsOnly: true,
    pickRadius: 18,
    nodeScale: 0.68,
    tileSize: 92,
    nodesPerTile: 4,
    autoExpand: false,
    autoExpandDistance: 180,
    visibleNodeBudget: 18000,
  },
  {
    level: 4,
    label: "Position View",
    maxDepth: Infinity,
    showHierarchyEdges: true,
    showRelationshipEdges: true,
    showHalos: false,
    clusterHiddenDescendants: false,
    clusterPositionsOnly: false,
    pickRadius: 16,
    nodeScale: 1,
    tileSize: 84,
    nodesPerTile: 6,
    autoExpand: false,
    autoExpandDistance: 150,
    visibleNodeBudget: 28000,
  },
];

// A tier is held until the camera has gone this far past its boundary, in the
// direction of the change. The zoom is lerped toward a target and a trackpad
// sends small deltas in both directions, so a camera hovering at 500 units
// crossed the boundary again and again and every node of the depth between
// the two tiers was hidden and shown with it (measured by
// scripts/frontend_stability.mjs: 7 to 14 nodes reversing 12 to 27 times in
// one 270-frame hover, 3,785 nodes going together on a deeper tree). One
// crossing in each direction is still one crossing; only the hovering is
// absorbed. The margin is relative so it means the same at every tier.
const TIER_HOLD_MARGIN = 0.10;
export const TIER_DWELL_MS = 300;
export { TIER_HOLD_MARGIN };

const HALO_ROOTS = new Set([
  "constitution",
  "legislative branch",
  "executive branch",
  "judicial branch",
  "independent agencies",
  "independent agency",
]);

function normalizeKey(value) {
  return String(value || "").trim().toLowerCase();
}

function getLevelForDistance(cameraDistance) {
  if (cameraDistance > DISTANCE_THRESHOLDS.COSMIC_VIEW) {
    return LEVELS[0];
  }
  if (cameraDistance > DISTANCE_THRESHOLDS.BRANCH_VIEW) {
    return LEVELS[1];
  }
  if (cameraDistance > DISTANCE_THRESHOLDS.AGENCY_VIEW) {
    return LEVELS[2];
  }
  if (cameraDistance > DISTANCE_THRESHOLDS.OFFICE_VIEW) {
    return LEVELS[3];
  }
  return LEVELS[4];
}

function getHaloNodeIds(rootNode) {
  const haloIds = new Set();
  if (!rootNode) {
    return haloIds;
  }

  haloIds.add(rootNode.data?.id);
  for (const child of rootNode.childObjs || []) {
    const normalizedName = normalizeKey(child.data?.name || child.data?.id);
    const normalizedType = normalizeKey(child.data?.type);
    if (
      HALO_ROOTS.has(normalizedName) ||
      normalizedType.includes("branch") ||
      normalizedType.includes("independent")
    ) {
      haloIds.add(child.data?.id);
    }
  }
  return haloIds;
}

function getClusterKind(data) {
  const type = normalizeKey(data?.type);
  if (type.includes("agency")) {
    return "agency";
  }
  if (type.includes("bureau")) {
    return "bureau";
  }
  if (type.includes("office")) {
    return "office";
  }
  if (type.includes("position")) {
    return "positions";
  }
  return "group";
}

const CLUSTER_THRESHOLDS = {
  agency: { minDescendants: [12, 10, 8, 6, Infinity], collapseDistance: [9999, 360, 280, 220, 0] },
  bureau: { minDescendants: [10, 8, 7, 5, Infinity], collapseDistance: [9999, 320, 240, 190, 0] },
  office: { minDescendants: [8, 6, 5, 4, Infinity], collapseDistance: [9999, 260, 190, 150, 0] },
  positions: { minDescendants: [6, 5, 4, 3, Infinity], collapseDistance: [9999, 220, 165, 135, 0] },
  group: { minDescendants: [8, 7, 6, 5, Infinity], collapseDistance: [9999, 280, 220, 180, 0] },
};

export function createLodManager({ maxDepth = Infinity } = {}) {
  let heldLevel = null;
  let lastChangeAt = -Infinity;
  let lastChangeDir = 0;
  // The tier for a distance, given the tier the last frame held. Two
  // hysteresis rules: a margin (the camera must pass a boundary by
  // TIER_HOLD_MARGIN before the tier follows) and a dwell (a tier change that
  // reverses the last one waits TIER_DWELL_MS; one that continues in the same
  // direction, a fast zoom through two tiers, does not).
  function levelWithHold(cameraDistance, now) {
    const raw = getLevelForDistance(cameraDistance);
    if (heldLevel === null || !Number.isFinite(cameraDistance) || raw.level === heldLevel.level) {
      heldLevel = raw;
      return raw;
    }
    let candidate = heldLevel;
    if (raw.level < heldLevel.level) {
      const out = getLevelForDistance(cameraDistance / (1 + TIER_HOLD_MARGIN));
      if (out.level < heldLevel.level) candidate = out;
    } else {
      const inward = getLevelForDistance(cameraDistance * (1 + TIER_HOLD_MARGIN));
      if (inward.level > heldLevel.level) candidate = inward;
    }
    if (candidate === heldLevel || candidate.level === heldLevel.level) return heldLevel;
    const dir = Math.sign(candidate.level - heldLevel.level);
    if (dir !== lastChangeDir && now - lastChangeAt < TIER_DWELL_MS) {
      return heldLevel;
    }
    heldLevel = candidate;
    lastChangeAt = now;
    lastChangeDir = dir;
    return heldLevel;
  }
  return {
    thresholds: DISTANCE_THRESHOLDS,
    holdMargin: TIER_HOLD_MARGIN,
    dwellMs: TIER_DWELL_MS,
    levels: LEVELS,
    updateLOD({ cameraDistance, rootNode, maxDepthFilter = Infinity, now = (typeof performance !== "undefined" ? performance.now() : Date.now()) }) {
      const levelConfig = levelWithHold(cameraDistance, now);
      const manualDepth = Number.isFinite(maxDepthFilter)
        ? Math.min(maxDepthFilter, maxDepth)
        : maxDepth;
      // An explicit manual depth filter (set below the global max) overrides
      // the tier's automatic cap so deep data stays reachable at any zoom;
      // otherwise the tier cap provides the automatic default.
      const visibleDepth = manualDepth < maxDepth
        ? manualDepth
        : Math.min(maxDepth, levelConfig.maxDepth);
      return {
        ...levelConfig,
        cameraDistance,
        visibleDepth,
        haloNodeIds: getHaloNodeIds(rootNode),
      };
    },
    getNodeScale(cameraDistance, lodState) {
      if (lodState.level === 4) {
        return Math.min(1, Math.max(0.3, 1 / Math.max(cameraDistance / 60, 1)));
      }
      return lodState.nodeScale;
    },
    shouldRenderNode(nodeObj, lodState) {
      if (!nodeObj?.visible || nodeObj.depth > lodState.visibleDepth) {
        return false;
      }
      if (lodState.level === 0) {
        return lodState.haloNodeIds.has(nodeObj.data?.id);
      }
      return true;
    },
    shouldRenderHalo(nodeObj, lodState) {
      if (!lodState.showHalos || !nodeObj?.visible) {
        return false;
      }
      return lodState.haloNodeIds.has(nodeObj.data?.id);
    },
    getClusterPolicy(nodeObj, lodState) {
      const kind = getClusterKind(nodeObj?.data);
      const policy = CLUSTER_THRESHOLDS[kind] || CLUSTER_THRESHOLDS.group;
      return {
        kind,
        minDescendants: policy.minDescendants[lodState.level],
        collapseDistance: policy.collapseDistance[lodState.level],
      };
    },
    shouldClusterNode(nodeObj, lodState) {
      if (!lodState.clusterHiddenDescendants || !nodeObj?.visible) {
        return false;
      }
      const maxNodeDepth = nodeObj.data?.__meta?.maxDepth ?? nodeObj.depth;
      if (maxNodeDepth <= lodState.visibleDepth) {
        return false;
      }
      if (lodState.clusterPositionsOnly) {
        return nodeObj.depth >= lodState.visibleDepth - 1;
      }
      return nodeObj.depth <= lodState.visibleDepth;
    },
  };
}

export { DISTANCE_THRESHOLDS, LEVELS };
