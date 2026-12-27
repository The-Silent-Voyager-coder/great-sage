import { initializeApp } from "https://www.gstatic.com/firebasejs/11.4.0/firebase-app.js";
import {
  getAuth,
  GoogleAuthProvider,
  onAuthStateChanged,
  signInWithPopup,
  signOut,
} from "https://www.gstatic.com/firebasejs/11.4.0/firebase-auth.js";
import {
  collection,
  deleteDoc,
  doc,
  getDoc,
  getDocFromServer,
  getDocs,
  getFirestore,
  initializeFirestore,
  limit,
  query,
  serverTimestamp,
  setDoc,
  updateDoc,
  where,
} from "https://www.gstatic.com/firebasejs/11.4.0/firebase-firestore.js";

const OperationType = Object.freeze({
  CREATE: "create",
  UPDATE: "update",
  DELETE: "delete",
  LIST: "list",
  GET: "get",
  WRITE: "write",
});

const ID_RE = /^[a-zA-Z0-9_-]{1,128}$/;

let app = null;
let auth = null;
let db = null;
let googleProvider = null;
let currentUser = null;
let ready = false;
let initPromise = null;
let authListener = null;

function sanitizeId(raw, fallbackPrefix = "doc") {
  const s = String(raw || "").replace(/[^a-zA-Z0-9_-]/g, "_").slice(0, 128);
  if (s && ID_RE.test(s)) return s;
  return `${fallbackPrefix}_${Date.now()}`;
}

function clip(value, maxLen) {
  const str = String(value ?? "");
  return str.length > maxLen ? str.slice(0, maxLen) : str;
}

function optClip(value, maxLen) {
  if (value === null || value === undefined || value === "") return null;
  return clip(value, maxLen);
}

function handleFirestoreError(error, operationType, path) {
  const errInfo = {
    error: error instanceof Error ? error.message : String(error),
    authInfo: {
      userId: auth?.currentUser?.uid || null,
      email: auth?.currentUser?.email || null,
      emailVerified: auth?.currentUser?.emailVerified ?? null,
      isAnonymous: auth?.currentUser?.isAnonymous ?? null,
      tenantId: auth?.currentUser?.tenantId || null,
      providerInfo: (auth?.currentUser?.providerData || []).map((p) => ({
        providerId: p.providerId,
        email: p.email,
      })),
    },
    operationType,
    path,
  };
  console.error("Firestore Error: ", JSON.stringify(errInfo));
  throw new Error(JSON.stringify(errInfo));
}

async function testConnection() {
  if (!db) return;
  try {
    await getDocFromServer(doc(db, "test", "connection"));
  } catch (error) {
    const msg = error instanceof Error ? error.message : String(error);
    if (msg.includes("the client is offline") && (typeof navigator === "undefined" || navigator.onLine !== false)) {
      console.error("Please check your Firebase configuration.");
    }
  }
}

function ensureAuth() {
  if (!ready || !db || !currentUser || !currentUser.uid) return null;
  return currentUser.uid;
}

function tsToIso(val) {
  if (!val) return new Date().toISOString();
  if (typeof val === "string") return val;
  if (typeof val.toDate === "function") return val.toDate().toISOString();
  return new Date().toISOString();
}

function cleanChatMessages(list) {
  if (!Array.isArray(list)) return [];
  return list.slice(-100).map((m) => {
    const entry = {
      role: m?.role === "assistant" ? "assistant" : "user",
      content: clip(m?.content || "", 8000),
      created_at: clip(m?.created_at || new Date().toISOString(), 64),
    };
    if (m?.provider) entry.provider = clip(m.provider, 64);
    if (m?.model) entry.model = clip(m.model, 160);
    if (m?.usage && typeof m.usage === "object") {
      const u = {};
      if (Number.isFinite(Number(m.usage.prompt_tokens))) u.prompt_tokens = Number(m.usage.prompt_tokens);
      if (Number.isFinite(Number(m.usage.completion_tokens))) u.completion_tokens = Number(m.usage.completion_tokens);
      if (Number.isFinite(Number(m.usage.total_tokens))) u.total_tokens = Number(m.usage.total_tokens);
      if (Object.keys(u).length) entry.usage = u;
    }
    return entry;
  });
}

function cleanPlanSteps(list) {
  if (!Array.isArray(list)) return [];
  return list.slice(0, 25).map((s, idx) => ({
    id: sanitizeId(s?.id, `step_${idx + 1}`),
    sequence: Number.isFinite(Number(s?.sequence)) ? Number(s.sequence) : idx + 1,
    description: clip(s?.description || `Step ${idx + 1}`, 200),
    tool_id: clip(s?.tool_id || "system.info", 120),
    arguments_preview: clip(s?.arguments_preview || "{}", 600),
    risk_estimate: ["safe", "low", "medium", "high", "critical"].includes(s?.risk_estimate) ? s.risk_estimate : "low",
    acceptance_criteria: clip(s?.acceptance_criteria || "", 300),
    rollback_hint: optClip(s?.rollback_hint, 300),
    depends_on: Array.isArray(s?.depends_on) ? s.depends_on.slice(0, 10).map((d) => sanitizeId(d, "step")) : [],
  }));
}

function cleanStepResults(list) {
  if (!Array.isArray(list)) return [];
  return list.slice(0, 25).map((r, idx) => ({
    step_id: sanitizeId(r?.step_id, `step_${idx + 1}`),
    sequence: Number.isFinite(Number(r?.sequence)) ? Number(r.sequence) : idx + 1,
    tool_id: clip(r?.tool_id || "system.info", 120),
    success: Boolean(r?.success),
    duration_ms: Number.isFinite(Number(r?.duration_ms)) ? Math.max(0, Number(r.duration_ms)) : 0,
    error: optClip(r?.error, 400),
  }));
}

async function init(onAuthChange) {
  authListener = typeof onAuthChange === "function" ? onAuthChange : null;
  if (initPromise) return initPromise;
  initPromise = (async () => {
    try {
      const resp = await fetch("/firebase-applet-config.json", { cache: "no-store" });
      if (!resp.ok) {
        ready = false;
        if (authListener) authListener({ ready: false, user: null, error: "Firebase config unavailable" });
        return false;
      }
      const cfg = await resp.json();
      if (!cfg?.projectId || !cfg?.firestoreDatabaseId || !cfg?.apiKey) {
        ready = false;
        if (authListener) authListener({ ready: false, user: null, error: "Firebase config incomplete" });
        return false;
      }
      app = initializeApp(cfg);
      auth = getAuth(app);
      try {
        db = initializeFirestore(
          app,
          { experimentalForceLongPolling: true },
          cfg.firestoreDatabaseId
        );
      } catch (_err) {
        db = getFirestore(app, cfg.firestoreDatabaseId);
      }
      googleProvider = new GoogleAuthProvider();
      ready = true;

      onAuthStateChanged(auth, async (user) => {
        currentUser = user || null;
        if (currentUser) {
          testConnection();
        }
        if (authListener) {
          authListener({
            ready: true,
            user: currentUser
              ? { uid: currentUser.uid, email: currentUser.email || "", displayName: currentUser.displayName || "" }
              : null,
          });
        }
      });
      return true;
    } catch (err) {
      ready = false;
      if (authListener) authListener({ ready: false, user: null, error: err?.message || "Sync unavailable" });
      return false;
    }
  })();
  return initPromise;
}

async function signInWithGoogle() {
  if (!auth || !googleProvider) throw new Error("Cloud sync is not initialized.");
  const res = await signInWithPopup(auth, googleProvider);
  currentUser = res.user;
  return { uid: res.user.uid, email: res.user.email || "", displayName: res.user.displayName || "" };
}

async function logOut() {
  if (!auth) return;
  await signOut(auth);
  currentUser = null;
}

async function listUserCollection(sub, maxItems = 50) {
  const uid = ensureAuth();
  if (!uid) return [];
  const path = `users/${uid}/${sub}`;
  try {
    const q = query(collection(db, path), where("ownerId", "==", uid), limit(maxItems));
    const snap = await getDocs(q);
    return snap.docs.map((d) => ({ id: d.id, ...d.data() }));
  } catch (error) {
    handleFirestoreError(error, OperationType.LIST, path);
  }
}

async function pullAll() {
  const uid = ensureAuth();
  if (!uid) return null;
  const [chatSessions, memories, plans, tasks, agentRuns, workspaces, auditLog] = await Promise.all([
    listUserCollection("chatSessions", 50),
    listUserCollection("memories", 50),
    listUserCollection("plans", 25),
    listUserCollection("tasks", 25),
    listUserCollection("agentRuns", 20),
    listUserCollection("workspaces", 25),
    listUserCollection("auditLog", 50),
  ]);

  return {
    chatSessions: chatSessions.map((c) => ({
      id: c.id,
      title: c.title || "Conversation",
      messages: Array.isArray(c.messages) ? c.messages : [],
      created_at: tsToIso(c.createdAt),
      updated_at: tsToIso(c.updatedAt),
    })),
    memories: memories.map((m) => ({
      id: m.id,
      type: m.type || "long_term",
      content: m.content || "",
      source: m.source || "dashboard",
      provenance: m.provenance || "user_explicit",
      confidence: Number.isFinite(Number(m.confidence)) ? Number(m.confidence) : 0.8,
      expires_at: m.expiresAt || null,
      session_id: m.sessionId || null,
      deleted: Boolean(m.deleted),
      created_at: tsToIso(m.createdAt),
      updated_at: tsToIso(m.updatedAt),
    })),
    plans: plans.map((p) => ({
      id: p.id,
      goal: p.goal || "",
      status: p.status || "draft",
      workspace_id: p.workspaceId || null,
      workspace_root: p.workspaceRoot || null,
      task_id: p.taskId || null,
      step_count: Number(p.stepCount) || (Array.isArray(p.steps) ? p.steps.length : 0),
      steps: Array.isArray(p.steps) ? p.steps : [],
      created_at: tsToIso(p.createdAt),
      updated_at: tsToIso(p.updatedAt),
    })),
    tasks: tasks.map((t) => ({
      id: t.id,
      task_id: t.id,
      plan_id: t.planId,
      goal: t.goal || "",
      state: t.state || "pending",
      current_step: Number(t.currentStep) || 0,
      total_steps: Number(t.totalSteps) || 0,
      completed_steps: Number(t.completedSteps) || 0,
      failed_steps: Number(t.failedSteps) || 0,
      error: t.error || null,
      step_results: Array.isArray(t.stepResults) ? t.stepResults : [],
      created_at: tsToIso(t.createdAt),
      updated_at: tsToIso(t.updatedAt),
    })),
    agentRuns: agentRuns.map((r) => ({
      task_id: r.taskId || r.id,
      state: r.state || "completed",
      source: "control",
      provider: r.provider || "mock",
      model: r.model || "mock-sage-v1",
      steps: Number(r.steps) || 0,
      tool_calls: Number(r.toolCalls) || 0,
      failed_tool_calls: Number(r.failedToolCalls) || 0,
      duration_ms: Number(r.durationMs) || 0,
      prompt_tokens: r.promptTokens ?? null,
      completion_tokens: r.completionTokens ?? null,
      total_tokens: r.totalTokens ?? null,
      tool_ids: Array.isArray(r.toolIds) ? r.toolIds : [],
      content_length: Number(r.contentLength) || 0,
      prompt_length: Number(r.promptLength) || 0,
      started_at: tsToIso(r.createdAt),
      finished_at: tsToIso(r.updatedAt),
    })),
    workspaces: workspaces.map((w) => ({
      id: w.id,
      name: w.name || "workspace",
      root: w.root || "",
      project_type: w.projectType || "unknown",
      entry_points: Number(w.entryPoints) || 0,
      total_files: Number(w.totalFiles) || 0,
      total_dirs: Number(w.totalDirs) || 0,
      scanned_at: w.scannedAt || tsToIso(w.updatedAt),
    })),
    auditLog: auditLog.map((a) => ({
      timestamp: tsToIso(a.createdAt),
      event: a.event || "Event",
      source: a.source || "control",
      decision: a.decision || undefined,
      risk_level: a.riskLevel || undefined,
      tool_id: a.toolId || undefined,
    })),
  };
}

async function saveChatSession(session, messages) {
  const uid = ensureAuth();
  if (!uid || !session?.id) return;
  const id = sanitizeId(session.id, "chat");
  const path = `users/${uid}/chatSessions/${id}`;
  const cleanedMessages = cleanChatMessages(messages);
  const title = clip(session.title || cleanedMessages[0]?.content || "Conversation", 200) || "Conversation";
  const turns = Math.min(500, Math.floor(cleanedMessages.length / 2) || cleanedMessages.length);
  try {
    const ref = doc(db, path);
    const snap = await getDoc(ref);
    if (snap.exists()) {
      await updateDoc(ref, {
        title,
        turns,
        messages: cleanedMessages,
        updatedAt: serverTimestamp(),
      });
    } else {
      await setDoc(ref, {
        ownerId: uid,
        title,
        turns,
        messages: cleanedMessages,
        createdAt: serverTimestamp(),
        updatedAt: serverTimestamp(),
      });
    }
  } catch (error) {
    handleFirestoreError(error, OperationType.WRITE, path);
  }
}

async function deleteChatSession(id) {
  const uid = ensureAuth();
  if (!uid || !id) return;
  const path = `users/${uid}/chatSessions/${sanitizeId(id, "chat")}`;
  try {
    await deleteDoc(doc(db, path));
  } catch (error) {
    handleFirestoreError(error, OperationType.DELETE, path);
  }
}

async function clearChatSessions(ids) {
  const uid = ensureAuth();
  if (!uid || !Array.isArray(ids)) return;
  for (const id of ids.slice(0, 50)) {
    await deleteChatSession(id);
  }
}

async function saveMemory(mem) {
  const uid = ensureAuth();
  if (!uid || !mem?.id) return;
  const id = sanitizeId(mem.id, "mem");
  const path = `users/${uid}/memories/${id}`;
  const ref = doc(db, path);
  try {
    const snap = await getDoc(ref);
    if (snap.exists()) {
      const payload = {
        content: clip(mem.content || "", 8000) || "(empty)",
        confidence: Math.min(1, Math.max(0, Number.isFinite(Number(mem.confidence)) ? Number(mem.confidence) : 0.8)),
        expiresAt: optClip(mem.expires_at, 64),
        updatedAt: serverTimestamp(),
      };
      await updateDoc(ref, payload);
    } else {
      await setDoc(ref, {
        ownerId: uid,
        type: ["working", "long_term", "episodic", "semantic"].includes(mem.type) ? mem.type : "long_term",
        content: clip(mem.content || "", 8000) || "(empty)",
        source: clip(mem.source || "dashboard", 120) || "dashboard",
        provenance: clip(mem.provenance || "user_explicit", 120) || "user_explicit",
        confidence: Math.min(1, Math.max(0, Number.isFinite(Number(mem.confidence)) ? Number(mem.confidence) : 0.8)),
        expiresAt: optClip(mem.expires_at, 64),
        sessionId: optClip(mem.session_id, 128),
        deleted: false,
        createdAt: serverTimestamp(),
        updatedAt: serverTimestamp(),
      });
    }
  } catch (error) {
    handleFirestoreError(error, OperationType.WRITE, path);
  }
}

async function softDeleteMemory(id) {
  const uid = ensureAuth();
  if (!uid || !id) return;
  const path = `users/${uid}/memories/${sanitizeId(id, "mem")}`;
  try {
    await updateDoc(doc(db, path), {
      deleted: true,
      updatedAt: serverTimestamp(),
    });
  } catch (error) {
    handleFirestoreError(error, OperationType.UPDATE, path);
  }
}

async function savePlan(plan) {
  const uid = ensureAuth();
  if (!uid || !plan?.id) return;
  const id = sanitizeId(plan.id, "plan");
  const path = `users/${uid}/plans/${id}`;
  const ref = doc(db, path);
  const validStatus = ["draft", "ready", "running", "completed", "failed", "cancelled"].includes(plan.status)
    ? plan.status
    : "draft";
  try {
    const snap = await getDoc(ref);
    if (!snap.exists()) {
      const steps = cleanPlanSteps(plan.steps);
      await setDoc(ref, {
        ownerId: uid,
        goal: clip(plan.goal || "Untitled plan", 600),
        status: "draft",
        workspaceId: optClip(plan.workspace_id, 128),
        workspaceRoot: optClip(plan.workspace_root, 1000),
        taskId: optClip(plan.task_id, 128),
        stepCount: Math.min(25, steps.length),
        steps,
        createdAt: serverTimestamp(),
        updatedAt: serverTimestamp(),
      });
      if (validStatus === "ready" || validStatus === "cancelled") {
        await updateDoc(ref, {
          status: validStatus,
          taskId: optClip(plan.task_id, 128),
          updatedAt: serverTimestamp(),
        });
      }
    } else {
      const existingStatus = snap.data().status;
      if (existingStatus === "completed" || existingStatus === "cancelled") return;
      await updateDoc(ref, {
        status: validStatus,
        taskId: optClip(plan.task_id, 128),
        updatedAt: serverTimestamp(),
      });
    }
  } catch (error) {
    handleFirestoreError(error, OperationType.WRITE, path);
  }
}

async function saveTask(task, backingPlan = null) {
  const uid = ensureAuth();
  if (!uid || !task?.id || !task?.plan_id) return;
  if (backingPlan) {
    await savePlan(backingPlan);
  }
  const id = sanitizeId(task.id, "task");
  const planId = sanitizeId(task.plan_id, "plan");
  const path = `users/${uid}/tasks/${id}`;
  const ref = doc(db, path);
  const validState = ["pending", "running", "paused", "completed", "failed", "cancelled", "timed_out"].includes(task.state)
    ? task.state
    : "pending";
  const stepResults = cleanStepResults(task.step_results);
  try {
    const snap = await getDoc(ref);
    if (!snap.exists()) {
      await setDoc(ref, {
        ownerId: uid,
        planId,
        goal: clip(task.goal || "Task", 600),
        state: validState,
        currentStep: Math.min(25, Math.max(0, Number(task.current_step) || 0)),
        totalSteps: Math.min(25, Math.max(0, Number(task.total_steps) || 0)),
        completedSteps: Math.min(25, Math.max(0, Number(task.completed_steps) || 0)),
        failedSteps: Math.min(25, Math.max(0, Number(task.failed_steps) || 0)),
        error: optClip(task.error, 600),
        stepResults,
        createdAt: serverTimestamp(),
        updatedAt: serverTimestamp(),
      });
    } else {
      const prev = snap.data().state;
      if (prev === "completed" || prev === "cancelled") return;
      await updateDoc(ref, {
        state: validState,
        currentStep: Math.min(25, Math.max(0, Number(task.current_step) || 0)),
        completedSteps: Math.min(25, Math.max(0, Number(task.completed_steps) || 0)),
        failedSteps: Math.min(25, Math.max(0, Number(task.failed_steps) || 0)),
        error: optClip(task.error, 600),
        stepResults,
        updatedAt: serverTimestamp(),
      });
    }
  } catch (error) {
    handleFirestoreError(error, OperationType.WRITE, path);
  }
}

async function saveAgentRun(run) {
  const uid = ensureAuth();
  if (!uid || !run?.task_id) return;
  const id = sanitizeId(run.task_id, "agent");
  const path = `users/${uid}/agentRuns/${id}`;
  const ref = doc(db, path);
  try {
    const snap = await getDoc(ref);
    if (snap.exists()) return;
    await setDoc(ref, {
      ownerId: uid,
      taskId: id,
      state: ["pending", "running", "completed", "failed", "cancelled", "timed_out", "limit_reached"].includes(run.state)
        ? run.state
        : "completed",
      provider: clip(run.provider || "mock", 64),
      model: clip(run.model || "mock-sage-v1", 160),
      steps: Math.min(25, Math.max(0, Number(run.steps) || 0)),
      toolCalls: Math.min(50, Math.max(0, Number(run.tool_calls) || 0)),
      failedToolCalls: Math.min(50, Math.max(0, Number(run.failed_tool_calls) || 0)),
      durationMs: Math.max(0, Number(run.duration_ms) || 0),
      promptTokens: Number.isFinite(Number(run.prompt_tokens)) ? Math.max(0, Number(run.prompt_tokens)) : null,
      completionTokens: Number.isFinite(Number(run.completion_tokens)) ? Math.max(0, Number(run.completion_tokens)) : null,
      totalTokens: Number.isFinite(Number(run.total_tokens)) ? Math.max(0, Number(run.total_tokens)) : null,
      toolIds: Array.isArray(run.tool_ids) ? run.tool_ids.slice(0, 50).map((t) => clip(t, 120)) : [],
      contentLength: Math.max(0, Number(run.content_length) || 0),
      promptLength: Math.max(0, Number(run.prompt_length) || 0),
      createdAt: serverTimestamp(),
      updatedAt: serverTimestamp(),
    });
  } catch (error) {
    handleFirestoreError(error, OperationType.CREATE, path);
  }
}

async function saveWorkspace(ws) {
  const uid = ensureAuth();
  if (!uid || !ws?.id) return;
  const id = sanitizeId(ws.id, "ws");
  const path = `users/${uid}/workspaces/${id}`;
  const ref = doc(db, path);
  try {
    const snap = await getDoc(ref);
    if (snap.exists()) {
      await updateDoc(ref, {
        name: clip(ws.name || "workspace", 120),
        projectType: clip(ws.project_type || "unknown", 64),
        entryPoints: Math.min(500, Math.max(0, Number(ws.entry_points) || 0)),
        totalFiles: Math.min(50000, Math.max(0, Number(ws.total_files) || 0)),
        totalDirs: Math.min(50000, Math.max(0, Number(ws.total_dirs) || 0)),
        scannedAt: clip(ws.scanned_at || new Date().toISOString(), 64),
        updatedAt: serverTimestamp(),
      });
    } else {
      await setDoc(ref, {
        ownerId: uid,
        name: clip(ws.name || "workspace", 120),
        root: clip(ws.root || ".", 1000),
        projectType: clip(ws.project_type || "unknown", 64),
        entryPoints: Math.min(500, Math.max(0, Number(ws.entry_points) || 0)),
        totalFiles: Math.min(50000, Math.max(0, Number(ws.total_files) || 0)),
        totalDirs: Math.min(50000, Math.max(0, Number(ws.total_dirs) || 0)),
        scannedAt: clip(ws.scanned_at || new Date().toISOString(), 64),
        createdAt: serverTimestamp(),
        updatedAt: serverTimestamp(),
      });
    }
  } catch (error) {
    handleFirestoreError(error, OperationType.WRITE, path);
  }
}

async function appendAudit(entry) {
  const uid = ensureAuth();
  if (!uid || !entry?.event) return;
  const id = sanitizeId(`aud_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`, "aud");
  const path = `users/${uid}/auditLog/${id}`;
  try {
    await setDoc(doc(db, path), {
      ownerId: uid,
      event: clip(entry.event, 120),
      source: clip(entry.source || "control", 64),
      decision: optClip(entry.decision, 32),
      riskLevel: optClip(entry.risk_level, 32),
      toolId: optClip(entry.tool_id, 120),
      createdAt: serverTimestamp(),
    });
  } catch (error) {
    handleFirestoreError(error, OperationType.CREATE, path);
  }
}

window.GreatSageSync = {
  init,
  signInWithGoogle,
  logOut,
  isSignedIn: () => Boolean(ensureAuth()),
  getUser: () =>
    currentUser
      ? { uid: currentUser.uid, email: currentUser.email || "", displayName: currentUser.displayName || "" }
      : null,
  pullAll,
  saveChatSession,
  deleteChatSession,
  clearChatSessions,
  saveMemory,
  softDeleteMemory,
  savePlan,
  saveTask,
  saveAgentRun,
  saveWorkspace,
  appendAudit,
};
