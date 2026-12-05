
import React, { useEffect, useState, useRef } from "react";
import { createRoot } from "react-dom/client";
import {
  Moon,
  Sun,
  LayoutDashboard,
  CalendarDays,
  FileText,
  Settings,
  Users,
  Plus,
  Search,
  Download,
  Trash2,
  RotateCcw,
  Check,
  LogOut,
  Upload,
  ChevronRight,
  Clock,
  ShieldCheck,
  Edit3,
  X,
  Archive,
  Sparkles
} from "lucide-react";
import "./style.css";

const API = import.meta.env.VITE_API_URL || "";

const LOGO = {
  chronicle: "/assets/chronicle-logo.png",
  app: "/assets/chronicle-app-icon.png",
  club: "/assets/arvr-club-logo.png"
};

function App() {
  const [token, setToken] = useState(localStorage.token || "");
  const [me, setMe] = useState(null);
  const [theme, setTheme] = useState(localStorage.theme || "dark");

  const [page, setPage] = useState("dashboard");
  const [events, setEvents] = useState([]);
  const [deleted, setDeleted] = useState([]);
  const [profile, setProfile] = useState({});
  const [users, setUsers] = useState([]);

  const [query, setQuery] = useState("");
  const [modal, setModal] = useState(false);
  const [editing, setEditing] = useState(null);
  const [notice, setNotice] = useState("");

  // Master PDF upload state
  const [masterFile, setMasterFile] = useState(null);
  const [uploadingMaster, setUploadingMaster] = useState(false);
  const masterFileRef = useRef(null);

  const [login, setLogin] = useState({
    email: "admin@chronicle.local",
    password: "ChangeMe123!"
  });

  const empty = {
    title: "",
    event_date: "",
    start_time: "",
    venue: "",
    description: "",
    objective: "",
    activities: "",
    outcomes: "",
    participants: "",
    resource_persons: "",
    highlights: ""
  };

  const [form, setForm] = useState(empty);

  function headers() {
    return {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {})
    };
  }

  async function api(path, opts = {}) {
    const response = await fetch(API + "/api" + path, {
      ...opts,
      headers: {
        ...headers(),
        ...(opts.headers || {})
      }
    });

    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Error(
        data.detail || data.message || `Request failed (${response.status})`
      );
    }

    return response.json();
  }

  async function refresh() {
    try {
      const [eventData, profileData] = await Promise.all([
        api("/events"),
        api("/profile")
      ]);

      setEvents(eventData);
      setProfile(profileData);

      if (me?.role === "admin") {
        const allEvents = await api("/events?include_deleted=true");

        setDeleted(
          allEvents.filter(event => event.deleted)
        );

        setUsers(await api("/users"));
      }
    } catch (error) {
      setNotice(error.message);
    }
  }

  // Theme
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.theme = theme;
  }, [theme]);

  // Restore login session
  useEffect(() => {
    if (token) {
      api("/me")
        .then(setMe)
        .catch(() => {
          setToken("");
          localStorage.removeItem("token");
        });
    }
  }, []);

  // Load dashboard data
  useEffect(() => {
    if (me) {
      refresh();
    }
  }, [me]);

  // Login
  async function signIn(event) {
    event.preventDefault();

    try {
      const data = await api("/login", {
        method: "POST",
        body: JSON.stringify(login)
      });

      setToken(data.access_token);
      localStorage.token = data.access_token;
      setMe(data.user);
      setNotice("");
    } catch (error) {
      setNotice(error.message);
    }
  }

  // Logout
  function logout() {
    localStorage.removeItem("token");
    setToken("");
    setMe(null);
    setEvents([]);
    setDeleted([]);
    setUsers([]);
  }

  // Save event
  async function saveEvent(event) {
    event.preventDefault();

    try {
      const data = await api(
        editing ? `/events/${editing.id}` : "/events",
        {
          method: editing ? "PUT" : "POST",
          body: JSON.stringify(form)
        }
      );

      await api(`/events/${data.id}/submit`, {
        method: "POST"
      });

      setModal(false);
      setEditing(null);
      setForm(empty);

      await refresh();

      setNotice("Event saved and submitted for approval.");
    } catch (error) {
      setNotice(error.message);
    }
  }

  // Common actions
  async function act(path, method = "POST", body = {}) {
    try {
      await api(path, {
        method,
        body: JSON.stringify(body)
      });

      await refresh();
      setNotice("Updated successfully.");
    } catch (error) {
      setNotice(error.message);
    }
  }

  // Export reports
  async function download(kind) {
    try {
      const response = await fetch(
        API + `/api/export/${kind}`,
        {
          headers: headers()
        }
      );

      if (!response.ok) {
        const data = await response.json().catch(() => ({}));

        throw new Error(
          data.detail || data.message || "Export failed."
        );
      }

      const blob = await response.blob();
      const url = URL.createObjectURL(blob);

      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `chronicle-report.${kind}`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();

      URL.revokeObjectURL(url);
    } catch (error) {
      setNotice(error.message);
    }
  }

  // Master PDF selection
  function selectMasterPDF(event) {
    const file = event.target.files?.[0] || null;

    setMasterFile(file);
    setNotice("");
  }

  // Master PDF upload
  async function uploadMasterPDF() {
    if (!masterFile) {
      setNotice("Please select your master PDF first.");
      return;
    }

    if (
      masterFile.type !== "application/pdf" &&
      !masterFile.name.toLowerCase().endsWith(".pdf")
    ) {
      setNotice("Please select a valid PDF file.");
      return;
    }

    if (!token) {
      setNotice("Your session has expired. Please sign in again.");
      return;
    }

    setUploadingMaster(true);
    setNotice("");

    try {
      const formData = new FormData();

      // Backend expects the multipart field named "file".
      formData.append("file", masterFile);

      const response = await fetch(API + "/api/master-pdf", {
        method: "POST",
        headers: {
          Authorization: `Bearer ${token}`
        },
        body: formData
      });

      const data = await response.json().catch(() => ({}));

      if (!response.ok) {
        throw new Error(
          data.detail ||
          data.message ||
          `Upload failed (HTTP ${response.status}).`
        );
      }

      setMasterFile(null);

      if (masterFileRef.current) {
        masterFileRef.current.value = "";
      }

      await refresh();

      setNotice(
        data.message ||
        "Master PDF uploaded successfully."
      );
    } catch (error) {
      setNotice(error.message || "Unable to upload the master PDF.");
    } finally {
      setUploadingMaster(false);
    }
  }

  // Navigation
  const nav = [
    ["dashboard", "Overview", LayoutDashboard],
    ["events", "Events", CalendarDays],
    ["reports", "Reports", FileText],
    ...(me?.role === "admin"
      ? [
          ["settings", "Club settings", Settings],
          ["members", "Members", Users],
          ["trash", "Recently deleted", Trash2]
        ]
      : [])
  ];

  // Login screen
  if (!me) {
    return (
      <div className="login-shell">
        <div className="login-card">

          <img
            className="login-brand-logo"
            src={LOGO.chronicle}
            alt="CHRONICLE"
          />

          <p className="eyebrow">
            CLUB DOCUMENTATION PLATFORM
          </p>

          <h1>
            CHRONICLE<span>.</span>
          </h1>

          <p className="muted">
            Every event. Every achievement.
            One lasting record.
          </p>

          <form onSubmit={signIn}>
            <label>Email</label>

            <input
              type="email"
              value={login.email}
              onChange={event =>
                setLogin({
                  ...login,
                  email: event.target.value
                })
              }
              required
            />

            <label>Password</label>

            <input
              type="password"
              value={login.password}
              onChange={event =>
                setLogin({
                  ...login,
                  password: event.target.value
                })
              }
              required
            />

            <button className="primary full">
              Sign in <ChevronRight size={17} />
            </button>
          </form>

          <p className="hint">
            First launch: admin@chronicle.local · ChangeMe123!
          </p>

          {notice && (
            <p className="error">{notice}</p>
          )}

          <button
            className="theme-login"
            onClick={() =>
              setTheme(theme === "dark" ? "light" : "dark")
            }
          >
            {theme === "dark"
              ? <Sun size={16} />
              : <Moon size={16} />}

            {theme === "dark" ? "Light" : "Dark"} mode
          </button>
        </div>
      </div>
    );
  }

  const visible = events.filter(event =>
    event.title.toLowerCase().includes(query.toLowerCase())
  );

  return (
    <div className="app">

      {/* SIDEBAR */}
      <aside className="sidebar">

        <div className="brand">
          <img
            className="sidebar-brand-logo"
            src={LOGO.app}
            alt="CHRONICLE"
          />

          <div>
            <b>CHRONICLE</b>
            <small>CLUB WORKSPACE</small>
          </div>
        </div>

        <div className="workspace">
          <img
            className="club-logo"
            src={LOGO.club}
            alt="AR/VR Club"
          />

          <div>
            <b>AR/VR Club</b>
            <small>Pragati Engineering College</small>
          </div>
        </div>

        <p className="nav-label">WORKSPACE</p>

        {nav.map(([id, label, Icon]) => (
          <button
            key={id}
            className={`nav-item ${page === id ? "active" : ""}`}
            onClick={() => setPage(id)}
          >
            <Icon size={18} />

            {label}

            {id === "trash" && deleted.length > 0 && (
              <span className="count">
                {deleted.length}
              </span>
            )}
          </button>
        ))}

        <div className="sidebar-bottom">
          <div className="user-mini">

            <span className="avatar">
              {me.name?.[0]}
            </span>

            <div>
              <b>{me.name}</b>
              <small>{me.role}</small>
            </div>

            <button
              className="icon-btn"
              onClick={logout}
              title="Sign out"
            >
              <LogOut size={17} />
            </button>

          </div>
        </div>
      </aside>

      {/* MAIN CONTENT */}
      <main className="main">

        <header className="topbar">
          <div>
            <span className="crumb">AR/VR CLUB</span>
            <ChevronRight size={14} />

            <b>
              {nav.find(item => item[0] === page)?.[1] || "Workspace"}
            </b>
          </div>

          <div className="top-actions">

            <span className="role-pill">
              <ShieldCheck size={14} />
              {me.role}
            </span>

            <button
              className="icon-btn"
              onClick={() =>
                setTheme(theme === "dark" ? "light" : "dark")
              }
              title="Toggle theme"
            >
              {theme === "dark"
                ? <Sun size={18} />
                : <Moon size={18} />}
            </button>

          </div>
        </header>

        <div className="content">

          {notice && (
            <div
              className="notice"
              onClick={() => setNotice("")}
            >
              {notice}
              <X size={15} />
            </div>
          )}

          {/* DASHBOARD */}
          {page === "dashboard" && (
            <>
              <div className="welcome">
                <div>
                  <p className="eyebrow">
                    YOUR CLUB, ORGANIZED
                  </p>

                  <h1>
                    Good to see you, {me.name.split(" ")[0]}.
                  </h1>

                  <p className="muted">
                    Keep every event documented, approved and ready to publish.
                  </p>
                </div>

                {me.role !== "viewer" && (
                  <button
                    className="primary"
                    onClick={() => {
                      setEditing(null);
                      setForm(empty);
                      setModal(true);
                    }}
                  >
                    <Plus size={17} />
                    New event
                  </button>
                )}
              </div>

              <div className="stats">
                <Stat
                  label="Total events"
                  value={events.length}
                  icon={CalendarDays}
                />

                <Stat
                  label="Awaiting approval"
                  value={events.filter(e => e.status === "pending").length}
                  icon={Clock}
                />

                <Stat
                  label="Approved"
                  value={events.filter(e => e.status === "approved").length}
                  icon={Check}
                />

                <Stat
                  label="Recently deleted"
                  value={deleted.length}
                  icon={Archive}
                />
              </div>

              <div className="section-head">
                <div>
                  <h2>Recent events</h2>
                  <p className="muted">
                    Your latest club documentation
                  </p>
                </div>

                <button
                  className="text-btn"
                  onClick={() => setPage("events")}
                >
                  View all <ChevronRight size={15} />
                </button>
              </div>

              <EventTable
                events={events.slice(0, 5)}
                me={me}
                edit={event => {
                  setEditing(event);
                  setForm(event);
                  setModal(true);
                }}
                act={act}
              />
            </>
          )}

          {/* EVENTS */}
          {page === "events" && (
            <>
              <div className="page-head">
                <div>
                  <p className="eyebrow">EVENT LIBRARY</p>
                  <h1>Events</h1>
                  <p className="muted">
                    Create, review and manage club event records.
                  </p>
                </div>

                {me.role !== "viewer" && (
                  <button
                    className="primary"
                    onClick={() => {
                      setEditing(null);
                      setForm(empty);
                      setModal(true);
                    }}
                  >
                    <Plus size={17} />
                    New event
                  </button>
                )}
              </div>

              <div className="toolbar">
                <div className="search">
                  <Search size={17} />

                  <input
                    placeholder="Search events..."
                    value={query}
                    onChange={event => setQuery(event.target.value)}
                  />
                </div>

                <span className="muted small-text">
                  {visible.length} records
                </span>
              </div>

              <EventTable
                events={visible}
                me={me}
                edit={event => {
                  setEditing(event);
                  setForm(event);
                  setModal(true);
                }}
                act={act}
              />
            </>
          )}

          {/* REPORTS */}
          {page === "reports" && (
            <>
              <div className="page-head">
                <div>
                  <p className="eyebrow">DOCUMENT CENTER</p>
                  <h1>Reports & exports</h1>
                  <p className="muted">
                    Generate documents from approved event records.
                  </p>
                </div>
              </div>

              <div className="export-grid">

                <div className="export-card">
                  <div className="export-icon">
                    <FileText />
                  </div>

                  <h3>PDF report</h3>

                  <p className="muted">
                    Share-ready report with a contents page and event sections.
                  </p>

                  <button
                    className="primary"
                    onClick={() => download("pdf")}
                  >
                    <Download size={16} />
                    Generate PDF
                  </button>
                </div>

                <div className="export-card">
                  <div className="export-icon doc">
                    <FileText />
                  </div>

                  <h3>Word document</h3>

                  <p className="muted">
                    Editable DOCX version for further adjustments.
                  </p>

                  <button
                    className="secondary"
                    onClick={() => download("docx")}
                  >
                    <Download size={16} />
                    Generate DOCX
                  </button>
                </div>

              </div>

              <div className="callout">
                <Sparkles size={18} />

                <div>
                  <b>AI-assisted writing</b>

                  <p>
                    Draft content with your preferred AI tool, paste it into
                    the event form, review it, then submit it for approval.
                    AI integration can be enabled later with a provider key.
                  </p>
                </div>
              </div>
            </>
          )}

          {/* CLUB SETTINGS */}
          {page === "settings" && (
            <>
              <div className="page-head">
                <div>
                  <p className="eyebrow">ADMINISTRATION</p>
                  <h1>Club profile & leadership</h1>
                  <p className="muted">
                    Update once. New event drafts inherit the latest club details.
                  </p>
                </div>
              </div>

              <div className="settings-card">
                <h3>Club identity</h3>

                <div className="form-grid">
                  <ProfileField
                    label="Institution"
                    k="institution"
                    profile={profile}
                    set={setProfile}
                  />

                  <ProfileField
                    label="Club name"
                    k="club_name"
                    profile={profile}
                    set={setProfile}
                  />

                  <ProfileField
                    label="Academic year"
                    k="academic_year"
                    profile={profile}
                    set={setProfile}
                  />

                  <ProfileField
                    label="Faculty coordinator"
                    k="faculty_coordinator"
                    profile={profile}
                    set={setProfile}
                  />

                  <ProfileField
                    label="Club president"
                    k="president"
                    profile={profile}
                    set={setProfile}
                  />

                  <ProfileField
                    label="Head of Department (HOD)"
                    k="hod"
                    profile={profile}
                    set={setProfile}
                  />
                </div>

                <button
                  className="primary"
                  onClick={() => act("/profile", "PUT", profile)}
                >
                  Save club profile
                </button>

                <p className="hint">
                  Changes apply to future events by default.
                  Existing event records keep their saved names.
                  Update selected historical events manually when required.
                </p>
              </div>

              {/* MASTER PDF UPLOAD */}
              <div className="settings-card">
                <h3>Master PDF source</h3>

                <p className="muted">
                  Store the original 49-page report safely.
                  Uploading it imports the historical event records.
                </p>

                <div className="master-upload">

                  <input
                    ref={masterFileRef}
                    type="file"
                    accept=".pdf,application/pdf"
                    onChange={selectMasterPDF}
                    disabled={uploadingMaster}
                  />

                  {masterFile && (
                    <p className="hint">
                      Selected file: <b>{masterFile.name}</b>
                      {" "}({(masterFile.size / (1024 * 1024)).toFixed(2)} MB)
                    </p>
                  )}

                  <button
                    type="button"
                    className="secondary"
                    onClick={uploadMasterPDF}
                    disabled={!masterFile || uploadingMaster}
                  >
                    <Upload size={16} />

                    {uploadingMaster
                      ? "Uploading master PDF..."
                      : "Upload master PDF"}
                  </button>

                </div>

                <p className="hint">
                  Select the original AR/VR Club All Reports.pdf file.
                  Do not upload a generated report as the master source.
                </p>
              </div>
            </>
          )}

          {/* MEMBERS */}
          {page === "members" && (
            <>
              <div className="page-head">
                <div>
                  <p className="eyebrow">ACCESS CONTROL</p>
                  <h1>Members</h1>
                  <p className="muted">
                    Manage who can create, approve and view reports.
                  </p>
                </div>
              </div>

              <div className="settings-card">
                <h3>Club members</h3>

                {users.map(user => (
                  <div className="member-row" key={user.id}>
                    <span className="avatar">
                      {user.name[0]}
                    </span>

                    <div className="member-info">
                      <b>{user.name}</b>
                      <small>{user.email}</small>
                    </div>

                    <span className="role-pill">
                      {user.role}
                    </span>
                  </div>
                ))}

                <AddMember
                  onAdd={async data => {
                    try {
                      await api("/users", {
                        method: "POST",
                        body: JSON.stringify(data)
                      });

                      await refresh();
                      setNotice("Member added.");
                    } catch (error) {
                      setNotice(error.message);
                    }
                  }}
                />
              </div>
            </>
          )}

          {/* TRASH */}
          {page === "trash" && (
            <>
              <div className="page-head">
                <div>
                  <p className="eyebrow">RECOVERY CENTER</p>
                  <h1>Recently deleted</h1>
                  <p className="muted">
                    Deleted events can be restored instead of being lost.
                  </p>
                </div>
              </div>

              <EventTable
                events={deleted}
                me={me}
                edit={() => {}}
                act={act}
                trash
              />
            </>
          )}

        </div>
      </main>

      {/* EVENT MODAL */}
      {modal && (
        <div className="modal-backdrop">

          <form
            className="event-modal"
            onSubmit={saveEvent}
          >

            <div className="modal-head">
              <div>
                <p className="eyebrow">
                  {editing ? "CORRECT EVENT" : "NEW RECORD"}
                </p>

                <h2>
                  {editing ? "Edit / redo event" : "Create event"}
                </h2>
              </div>

              <button
                type="button"
                className="icon-btn"
                onClick={() => setModal(false)}
              >
                <X />
              </button>
            </div>

            <div className="form-grid">
              <Field
                label="Event name"
                required
                value={form.title}
                set={value => setForm({ ...form, title: value })}
              />

              <Field
                label="Date"
                type="date"
                value={form.event_date}
                set={value => setForm({ ...form, event_date: value })}
              />

              <Field
                label="Time"
                value={form.start_time}
                set={value => setForm({ ...form, start_time: value })}
              />

              <Field
                label="Venue"
                value={form.venue}
                set={value => setForm({ ...form, venue: value })}
              />

              <Field
                label="Participants"
                value={form.participants}
                set={value => setForm({ ...form, participants: value })}
              />

              <Field
                label="Resource persons"
                value={form.resource_persons}
                set={value => setForm({ ...form, resource_persons: value })}
              />
            </div>

            {[
              "description",
              "objective",
              "activities",
              "outcomes",
              "highlights"
            ].map(key => (
              <label className="wide-field" key={key}>
                {key[0].toUpperCase() + key.slice(1)}

                <textarea
                  rows="3"
                  value={form[key] || ""}
                  onChange={event =>
                    setForm({
                      ...form,
                      [key]: event.target.value
                    })
                  }
                />
              </label>
            ))}

            <div className="modal-foot">
              <span className="hint">
                Saved as draft, then submitted for admin approval.
              </span>

              <button
                type="button"
                className="secondary"
                onClick={() => setModal(false)}
              >
                Cancel
              </button>

              <button className="primary">
                <Check size={16} />
                Save & submit
              </button>
            </div>

          </form>
        </div>
      )}

    </div>
  );
}

// STAT CARD
function Stat({ label, value, icon: Icon }) {
  return (
    <div className="stat">
      <div>
        <span>{label}</span>
        <strong>{value}</strong>
      </div>

      <div className="stat-icon">
        <Icon size={19} />
      </div>
    </div>
  );
}

// EVENT TABLE
function EventTable({ events, me, edit, act, trash = false }) {
  if (!events.length) {
    return (
      <div className="empty">
        <CalendarDays size={28} />
        <b>No events here yet</b>
        <span>New event records will appear here.</span>
      </div>
    );
  }

  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>EVENT</th>
            <th>DATE</th>
            <th>STATUS</th>
            <th>CREATED</th>
            <th></th>
          </tr>
        </thead>

        <tbody>
          {events.map(event => (
            <tr key={event.id}>
              <td>
                <b>{event.title}</b>
                <small>{event.venue || "Venue not added"}</small>
              </td>

              <td>{event.event_date || "—"}</td>

              <td>
                <span className={`status ${event.status}`}>
                  {event.status}
                </span>
              </td>

              <td>#{event.created_by}</td>

              <td>
                <div className="row-actions">

                  {trash ? (
                    <button
                      className="icon-btn"
                      title="Restore"
                      onClick={() =>
                        act(`/events/${event.id}/restore`)
                      }
                    >
                      <RotateCcw size={16} />
                    </button>
                  ) : (
                    <>
                      {(me.role === "admin" ||
                        me.id === event.created_by) && (
                        <button
                          className="icon-btn"
                          title="Edit / redo"
                          onClick={() => edit(event)}
                        >
                          <Edit3 size={16} />
                        </button>
                      )}

                      {me.role === "admin" &&
                        event.status === "pending" && (
                        <>
                          <button
                            className="icon-btn good"
                            title="Approve"
                            onClick={() =>
                              act(
                                `/events/${event.id}/approve`,
                                "POST",
                                { approved: true }
                              )
                            }
                          >
                            <Check size={16} />
                          </button>

                          <button
                            className="icon-btn"
                            title="Reject"
                            onClick={() =>
                              act(
                                `/events/${event.id}/approve`,
                                "POST",
                                { approved: false }
                              )
                            }
                          >
                            <X size={16} />
                          </button>
                        </>
                      )}

                      {me.role === "admin" && (
                        <button
                          className="icon-btn danger"
                          title="Move to recently deleted"
                          onClick={() =>
                            window.confirm(
                              "Move this event to Recently Deleted?"
                            ) &&
                            act(`/events/${event.id}`, "DELETE")
                          }
                        >
                          <Trash2 size={16} />
                        </button>
                      )}
                    </>
                  )}

                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// FORM FIELD
function Field({
  label,
  value,
  set,
  type = "text",
  required = false
}) {
  return (
    <label>
      {label}{required && " *"}

      <input
        required={required}
        type={type}
        value={value || ""}
        onChange={event => set(event.target.value)}
      />
    </label>
  );
}

// PROFILE FIELD
function ProfileField({ label, k, profile, set }) {
  return (
    <Field
      label={label}
      value={profile[k] || ""}
      set={value =>
        set({
          ...profile,
          [k]: value
        })
      }
    />
  );
}

// ADD MEMBER
function AddMember({ onAdd }) {
  const [show, setShow] = useState(false);

  const [data, setData] = useState({
    name: "",
    email: "",
    password: "",
    role: "editor"
  });

  return (
    <>
      <button
        type="button"
        className="secondary add-member"
        onClick={() => setShow(!show)}
      >
        <Plus size={16} />
        Add member
      </button>

      {show && (
        <form
          className="member-form"
          onSubmit={event => {
            event.preventDefault();
            onAdd(data);
            setShow(false);
          }}
        >
          <Field
            label="Full name"
            required
            value={data.name}
            set={value =>
              setData({ ...data, name: value })
            }
          />

          <Field
            label="Email"
            type="email"
            required
            value={data.email}
            set={value =>
              setData({ ...data, email: value })
            }
          />

          <Field
            label="Temporary password"
            required
            value={data.password}
            set={value =>
              setData({ ...data, password: value })
            }
          />

          <label>
            Role

            <select
              value={data.role}
              onChange={event =>
                setData({
                  ...data,
                  role: event.target.value
                })
              }
            >
              <option value="editor">Editor</option>
              <option value="viewer">Viewer</option>
              <option value="admin">Admin</option>
            </select>
          </label>

          <button className="primary">
            Create account
          </button>
        </form>
      )}
    </>
  );
}

createRoot(document.getElementById("root")).render(<App />);
