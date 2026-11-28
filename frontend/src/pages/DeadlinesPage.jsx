import { useEffect, useState } from "react";
import Workspace from "../components/Workspace";
import { api } from "../api";
import { authFetch } from "../auth";

const emptyProject = { title: "", deadline: "", text: "", completed: false };
const newModule = () => ({ id: crypto.randomUUID(), title: "", type: "work", hours: 1, description: "", study_resources: [] });

async function readAttachment(file) {
  if (!file) return undefined;
  if (file.size > 10 * 1024 * 1024) throw new Error("The file must be at most 10 MB.");
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve({ name: file.name, content: reader.result.split(",", 2)[1] });
    reader.onerror = () => reject(new Error("Could not read the selected file."));
    reader.readAsDataURL(file);
  });
}

function ProjectForm({ project, onSave, onCancel, busy }) {
  const [draft, setDraft] = useState(project || emptyProject);
  const [file, setFile] = useState(null);
  const update = (key, value) => setDraft({ ...draft, [key]: value });
  return <form className="planner-panel" onSubmit={(event) => { event.preventDefault(); onSave(draft, file); }}>
    <h2>{project ? "Edit project" : "Add a project"}</h2>
    <div className="planner-row">
      <label>Project name<input required value={draft.title} onChange={(e) => update("title", e.target.value)} /></label>
      <label>Deadline<input type="date" value={draft.deadline || ""} onChange={(e) => update("deadline", e.target.value)} /></label>
    </div>
    <label>Description<textarea rows={4} value={draft.text || ""} onChange={(e) => update("text", e.target.value)} /></label>
    <label>Project brief (PDF or DOCX)<input type="file" accept=".pdf,.docx" onChange={(e) => setFile(e.target.files[0])} /></label>
    {project && <label className="inline-check"><input type="checkbox" checked={!!draft.completed} onChange={(e) => update("completed", e.target.checked)} /> Mark project done</label>}
    <div className="planner-actions">
      <button type="button" className="modal-btn" disabled={busy} onClick={onCancel}>Cancel</button>
      <button className="modal-btn primary" disabled={busy}>{busy ? "Saving…" : "Save project"}</button>
    </div>
  </form>;
}

function ModulesForm({ items, setItems, onCancel, onSave, busy }) {
  const update = (index, key, value) => setItems(items.map((item, i) => i === index ? { ...item, [key]: value } : item));
  return <form className="planner-form" onSubmit={(e) => { e.preventDefault(); onSave(); }}>
    {items.map((item, index) => <div className="planner-panel" key={item.id}>
      <div className="planner-row">
        <label>Module name<input required value={item.title} onChange={(e) => update(index, "title", e.target.value)} /></label>
        <label>Hours<input type="number" min=".01" step="any" required value={item.hours} onChange={(e) => update(index, "hours", e.target.value)} /></label>
        <label>Type<select value={item.type} onChange={(e) => update(index, "type", e.target.value)}><option>work</option><option>study</option></select></label>
      </div>
      <label>Description<textarea value={item.description} onChange={(e) => update(index, "description", e.target.value)} /></label>
      <label>Study resources (one per line)<textarea value={Array.isArray(item.study_resources) ? item.study_resources.join("\n") : item.study_resources}
        onChange={(e) => update(index, "study_resources", e.target.value)} /></label>
      <button type="button" className="modal-btn" onClick={() => setItems(items.filter((_, i) => i !== index))}>Remove module</button>
    </div>)}
    <div className="planner-actions">
      <button type="button" className="modal-btn" onClick={() => setItems([...items, newModule()])}>Add module</button>
      <button type="button" className="modal-btn" disabled={busy} onClick={onCancel}>Cancel</button>
      <button className="modal-btn primary" disabled={busy}>{busy ? "Saving…" : "Save modules"}</button>
    </div>
  </form>;
}

function downloadFile(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function download(plan) {
  downloadFile(new Blob([JSON.stringify(plan, null, 2)], { type: "application/json" }), `${plan.project_id}-modules.json`);
}

export default function DeadlinesPage() {
  const [projects, setProjects] = useState([]);
  const [selected, setSelected] = useState(null);
  const [editing, setEditing] = useState(null);
  const [modules, setModules] = useState(null);
  const [showArchived, setShowArchived] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const refresh = async () => setProjects(await api("GET", "/api/projects"));

  useEffect(() => {
    refresh().catch((err) => setError(err.message)).finally(() => setLoading(false));
  }, []);

  async function run(label, fn) {
    setBusy(label);
    setError("");
    try { await fn(); } catch (err) { setError(err.message); } finally { setBusy(""); }
  }

  const project = selected?.project;
  const plan = selected?.plan;
  const attachments = selected?.attachments || [];
  const showingSamples = projects.some((p) => p.sample);
  const url = project ? `/api/projects/${project.id}` : "";
  const visible = projects.filter((p) => !!p.archived === showArchived);

  function downloadAttachment(file) {
    run("Downloading attachment", async () => {
      const response = await authFetch(`${url}/attachments/${file.index}${project.sample ? "?sample=1" : ""}`);
      if (!response.ok) throw new Error("Could not download this attachment.");
      downloadFile(await response.blob(), file.name.split(/[\\/]/).pop());
    });
  }

  function saveProject(draft, file) {
    run("Saving", async () => {
      const upload = await readAttachment(file);
      setSelected(await api(editing === "add" ? "POST" : "PUT", editing === "add" ? "/api/projects" : url, { ...draft, upload }));
      setEditing(null);
      await refresh();
    });
  }

  return <Workspace title="Deadlines">
    <div className="planner-heading">
      <div><h1>Deadlines</h1><p>Track projects and break them down when you’re ready to start.</p></div>
      <div className="planner-actions">
        <button className="modal-btn" disabled={!!busy} onClick={() => run("Syncing Classroom", refreshClassroom)}>{busy === "Syncing Classroom" ? "Syncing…" : "Sync Google Classroom"}</button>
        <button className="modal-btn primary" disabled={!!busy} onClick={() => { setSelected(null); setEditing("add"); setModules(null); }}>Add project</button>
      </div>
    </div>
    {error && <p className="status error" role="alert">{error}</p>}
    {busy === "Syncing Classroom" && <p role="status">If Google opens a sign-in window, finish connecting your Classroom account there.</p>}
    {editing === "add" && <ProjectForm onSave={saveProject} onCancel={() => setEditing(null)} busy={!!busy} />}
    <div className="deadlines-grid">
      <section className="planner-panel">
        <div className="planner-actions">
          <button className="modal-btn" aria-pressed={!showArchived} onClick={() => setShowArchived(false)}>Projects</button>
          <button className="modal-btn" aria-pressed={showArchived} onClick={() => setShowArchived(true)}>Archived</button>
        </div>
        {showingSamples && !showArchived && <p className="status">Sample projects from the saved Classroom run</p>}
        <div className={`project-list${showingSamples ? " sample-project-list" : ""}`}>
          {visible.map((p) => <button key={p.id} disabled={!!busy} className="project-row" aria-pressed={project?.id === p.id}
            onClick={() => run("Opening project", async () => {
              const details = await api("GET", `/api/projects/${p.id}${p.sample ? "?sample=1" : ""}`);
              setEditing(null); setModules(null); setSelected(details);
            })}>
            <strong>{p.title}</strong>
            <span>{p.deadline || "No due date"} · {p.status === "completed" ? "Done" : p.status === "planned" ? "Modules ready" : "Awaiting plan"}</span>
            {p.review_deletion && <span>Retention period ended · Review deletion</span>}
          </button>)}
        </div>
        {loading && <p className="status">Loading projects…</p>}
        {!loading && !visible.length && <p className="status">{showArchived ? "No archived projects." : "No projects yet."}</p>}
      </section>
      {project && <article className="planner-panel">
        <div className="planner-heading"><h2>{project.title}</h2><button className="modal-btn" disabled={!!busy}
          onClick={() => { setSelected(null); setEditing(null); setModules(null); }}>Close</button></div>
        {project.sample && <p className="status">Sample project</p>}
        <p>{project.deadline ? `Due ${project.deadline}` : "No due date"}</p>
        {project.text && <p className="project-description">{project.text}</p>}
        <h3>Attachments</h3>
        {attachments.length ? <ul className="project-attachments">{attachments.map((file) =>
          <li key={file.index}><button className="modal-btn" disabled={!!busy} onClick={() => downloadAttachment(file)}>{file.name}</button></li>
        )}</ul> : <p className="status">No saved attachments.</p>}
        {!project.sample && <div className="planner-actions">
          <button className="modal-btn" disabled={!!busy} onClick={() => setEditing("edit")}>Edit project</button>
          <button className="modal-btn" disabled={!!busy} onClick={() => run("Updating project", async () => {
            setSelected(await api("POST", url + "/archive")); await refresh();
          })}>{project.archived ? "Restore project" : "Archive project"}</button>
          {project.can_delete && <button className="modal-btn" disabled={!!busy} onClick={() => {
            if (window.confirm(`Permanently delete “${project.title}” and its modules and attachments? Gemini may keep a summary as a reference for future planning.`)) {
              run("Deleting project", async () => { await api("DELETE", url, { consent: true }); setSelected(null); await refresh(); });
            }
          }}>Delete permanently</button>}
        </div>}
        {!project.sample && !project.can_delete && project.deletion_available_on &&
          <p className="status">Available to delete on {project.deletion_available_on}.</p>}
        {selected?.notice && <p className="status" role="status">{selected.notice}</p>}
        {editing === "edit" && <ProjectForm key={project.id} project={project} onSave={saveProject} onCancel={() => setEditing(null)} busy={!!busy} />}
        <h3>Modules</h3>
        <div className="planner-actions">
          {!project.sample && project.status === "unplanned" && !project.archived && <button className="modal-btn primary" disabled={!!busy}
            onClick={() => run("Generating modules", async () => {
              setSelected(await api("POST", url + "/generate")); await refresh();
            })}>{busy === "Generating modules" ? "Generating…" : "Start with AI"}</button>}
          <button className="modal-btn" disabled={!!busy} onClick={() => setModules(plan?.modules?.length ? plan.modules : [newModule()])}>{plan?.modules?.length ? "Edit modules" : "Add modules"}</button>
          {plan?.modules?.length > 0 && <button className="modal-btn" onClick={() => download(plan)}>Download modules</button>}
        </div>
        {!modules && !plan?.modules?.length && <p className="status">No saved module plan.</p>}
        {modules ? <ModulesForm items={modules} setItems={setModules} busy={!!busy} onCancel={() => setModules(null)}
          onSave={() => run("Saving modules", async () => {
            setSelected(await api("PUT", url + "/modules", { sample: !!project.sample, modules: modules.map((m) => ({
              ...m, hours: Number(m.hours), study_resources: Array.isArray(m.study_resources) ? m.study_resources : m.study_resources.split("\n").filter(Boolean),
            })) }));
            setModules(null); await refresh();
          })} /> :
          (plan?.modules || []).map((m) => <details className="planner-slot project-module" key={m.id}>
            <summary><strong>{m.title}</strong> <span>{m.hours} h · {m.type}</span></summary>
            <p>{m.description}</p>
            {!!selected.module_slots?.[m.id]?.length && <ul className="module-times">
              {selected.module_slots[m.id].map((slot) => <li key={`${slot.date}@${slot.start}`}>
                {slot.date} · {slot.start}–{slot.end}{slot.end < slot.start ? " (+1 day)" : ""}
              </li>)}
            </ul>}
            {!!m.study_resources?.length && <ul>{m.study_resources.map((r, i) => <li key={i}>{r}</li>)}</ul>}
          </details>)}
      </article>}
    </div>
  </Workspace>;

  async function refreshClassroom() {
    setProjects(await api("POST", "/api/projects/sync"));
  }
}
