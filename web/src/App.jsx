import { useEffect, useMemo, useState } from "react";
import { api, exploreDemo, login, logout, verifyTwoFactor } from "./api.js";

function readTheme() {
  try {
    return localStorage.getItem("pp_theme") === "light" ? "light" : "dark";
  } catch {
    return "dark";
  }
}

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute("content", theme === "light" ? "#F5E6E8" : "#1B1B2F");
  try { localStorage.setItem("pp_theme", theme); } catch { /* ignore quota errors */ }
}

function ThemeToggle() {
  const [theme, setTheme] = useState(readTheme);
  useEffect(() => { applyTheme(theme); }, [theme]);
  return (
    <button className="btn secondary theme-toggle" type="button" onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>
      {theme === "dark" ? "Light look" : "Dark look"}
    </button>
  );
}

const TABS = [
  ["discover", "Discover"],
  ["matches", "Matches"],
  ["chat", "Chat"],
  ["community", "Groups"],
  ["hub", "Hub"],
  ["me", "Me"],
];

function splitList(value) {
  return value.split(",").map((item) => item.trim()).filter(Boolean);
}

export default function App() {
  const [me, setMe] = useState(null);
  const [tab, setTab] = useState("discover");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [authMode, setAuthMode] = useState("login");

  async function refreshMe() {
    try {
      setMe(await api("/auth/me"));
    } catch {
      setMe(null);
    }
  }

  useEffect(() => {
    applyTheme(readTheme());
    refreshMe();
    api("/config/public").then((cfg) => {
      if (cfg?.sentry_dsn) console.info("Sentry frontend DSN is set; add the browser SDK at deploy time.");
    }).catch(() => {});
  }, []);

  if (!me) {
    return <AuthScreen mode={authMode} setMode={setAuthMode} onAuthed={refreshMe} />;
  }

  const needsOnboarding = !me.date_of_birth;

  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand">Path & Partner</div>
        <div className="row">
          <ThemeToggle />
          <button className="btn secondary" onClick={() => { logout().finally(() => { setMe(null); setAuthMode("login"); setTab("discover"); }); }}>Sign out</button>
        </div>
      </header>
      <main className="page">
        {error && <p className="error">{error}</p>}
        {notice && <p className="notice">{notice}</p>}
        {needsOnboarding ? (
          <Onboarding me={me} onDone={refreshMe} />
        ) : (
          <>
            {tab === "discover" && <Discover me={me} setError={setError} setNotice={setNotice} />}
            {tab === "matches" && <Matches setError={setError} setTab={setTab} />}
            {tab === "chat" && <Chat me={me} setError={setError} />}
            {tab === "community" && <Community setError={setError} setNotice={setNotice} />}
            {tab === "hub" && <Hub setError={setError} setNotice={setNotice} />}
            {tab === "me" && <Profile me={me} onSaved={refreshMe} setError={setError} setNotice={setNotice} />}
            {me.is_admin && tab === "me" && <AdminQueue setError={setError} />}
      {me.is_admin && tab === "me" && <AdminVerifications setError={setError} />}
          </>
        )}
      </main>
      {!needsOnboarding && (
        <nav className="bottomnav">
          {TABS.map(([id, label]) => (
            <button key={id} className={tab === id ? "active" : ""} onClick={() => { setError(""); setNotice(""); setTab(id); }}>
              {label}
            </button>
          ))}
        </nav>
      )}
    </div>
  );
}

function AuthScreen({ mode, setMode, onAuthed }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [dob, setDob] = useState("");
  const [error, setError] = useState("");
  const [challenge, setChallenge] = useState(null);
  const [code, setCode] = useState("");
  const [remember, setRemember] = useState(false);
  const [setup, setSetup] = useState(null);
  const [recovery, setRecovery] = useState([]);

  async function submit(event) {
    event.preventDefault();
    setError("");
    try {
      if (challenge) {
        if (setup?.confirmed) {
          await onAuthed();
          return;
        }
        if (setup && !setup.confirmed) {
          const confirmed = await api("/auth/2fa/confirm", { method: "POST", body: { challenge_token: challenge, code } });
          setRecovery(confirmed.recovery_codes || []);
          setSetup({ ...setup, confirmed: true });
          return;
        }
        await verifyTwoFactor(challenge, code, remember);
        await onAuthed();
        return;
      }
      if (mode === "signup") {
        if (dob && !isAdult(dob)) throw new Error("You must be 18 or older to join.");
        await api("/auth/register", { method: "POST", body: { email, password, full_name: fullName, date_of_birth: dob || null } });
      }
      const result = await login(email, password);
      if (result.two_factor_setup_required) {
        setChallenge(result.challenge_token);
        setSetup(await api("/auth/2fa/setup", { method: "POST", body: { challenge_token: result.challenge_token } }));
        return;
      }
      if (result.two_factor_required) {
        setChallenge(result.challenge_token);
        return;
      }
      await onAuthed();
    } catch (err) {
      setError(err.message);
    }
  }

  return (
    <div className="hero">
      <div className="brand-lockup">
        <span className="brand-mark" aria-hidden="true"></span>
        <p className="brand-title">Path and Partner</p>
      </div>
      <p className="muted">Values-based discovery, with a private couples hub.</p>
      <h1>Meet people for who they are, not just a photo.</h1>
      <form className="card" onSubmit={submit}>
        <h2>{mode === "login" ? "Sign in" : "Create an account"}</h2>
        {mode === "signup" && (
          <>
            <label>Name</label>
            <input value={fullName} onChange={(e) => setFullName(e.target.value)} />
            <label>Date of birth</label>
            <input type="date" value={dob} onChange={(e) => setDob(e.target.value)} required />
          </>
        )}
        {!challenge && <>
        <label>Email</label>
        <input value={email} onChange={(e) => setEmail(e.target.value)} required />
        <label>Password</label>
        <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} required />
        </>}
        {challenge && <>
          <h3>{setup ? "Set up two-factor authentication" : "Enter your authenticator code"}</h3>
          {setup?.qr_data_url && <img src={setup.qr_data_url} alt="Authenticator QR code" width="180" height="180" />}
          {setup?.secret && <p className="muted">Or enter this key: {setup.secret}</p>}
          <label>Authenticator or recovery code</label>
          <input value={code} onChange={(e) => setCode(e.target.value)} required />
          {!setup && <label><input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} /> Remember this device</label>}
          {recovery.length > 0 && <p>Save these recovery codes: {recovery.join(", ")}</p>}
        </>}
        {mode === "signup" && <p className="muted">Use at least 10 characters, with upper and lower case letters and a number.</p>}
        {error && <p className="error">{error}</p>}
        <div className="row" style={{ marginTop: "1rem" }}>
          <button className="btn clay" type="submit">{challenge ? (recovery.length ? "Continue" : "Verify code") : mode === "login" ? "Sign in" : "Sign up"}</button>
          <button className="btn secondary" type="button" onClick={() => setMode(mode === "login" ? "signup" : "login")}>
            {mode === "login" ? "Sign Up" : "Have an account?"}
          </button>
        </div>
        <button className="btn secondary" type="button" style={{ marginTop: "0.8rem", width: "100%" }} onClick={async () => {
          setError("");
          try {
            await exploreDemo();
            await onAuthed();
          } catch (err) {
            setError(err.message);
          }
        }}>
          Explore demo
        </button>
        <p className="muted">Explore demo opens a seeded sample member so you can browse profiles, matches, chat, communities, and the couples hub.</p>
        <ThemeToggle />
      </form>
    </div>
  );
}

function isAdult(dob) {
  const birth = new Date(`${dob}T00:00:00`);
  const today = new Date();
  let age = today.getFullYear() - birth.getFullYear();
  const monthDiff = today.getMonth() - birth.getMonth();
  if (monthDiff < 0 || (monthDiff === 0 && today.getDate() < birth.getDate())) age -= 1;
  return age >= 18;
}

function VerifyId({ onDone, compact }) {
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  async function start() {
    setBusy(true);
    setMessage("");
    try {
      const result = await api("/verification/start", { method: "POST" });
      if (result.coming_soon || result.provider === "coming_soon") {
        setMessage("ID verification is coming soon.");
        return;
      }
      await openPersona(result);
      setMessage("Verification started. Your badge appears after Persona confirms the check.");
    } catch (err) {
      setMessage(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className={compact ? "" : "card"}>
      {!compact && <h2>Verify your ID</h2>}
      <p className="muted">Persona sandbox checks your ID. A verified badge shows on your profile after the check completes.</p>
      {message && <p className="notice">{message}</p>}
      <div className="row">
        <button className="btn clay" type="button" disabled={busy} onClick={start}>Verify your ID</button>
        {onDone && <button className="btn secondary" type="button" onClick={onDone}>Skip for now</button>}
      </div>
    </div>
  );
}

async function openPersona(result) {
  if (!result.inquiry_id) {
    if (result.hosted_flow_url) window.open(result.hosted_flow_url, "_blank", "noopener");
    return;
  }
  const Persona = await loadPersona();
  const client = new Persona.Client({
    inquiryId: result.inquiry_id,
    sessionToken: result.session_token || undefined,
    environment: "sandbox",
    onComplete: () => {},
  });
  client.open();
}

function loadPersona() {
  if (window.Persona) return Promise.resolve(window.Persona);
  return new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = "https://cdn.withpersona.com/dist/persona-v5.0.0.js";
    script.onload = () => resolve(window.Persona);
    script.onerror = () => reject(new Error("Persona could not be loaded."));
    document.head.appendChild(script);
  });
}

function Onboarding({ me, onDone }) {
  const [dob, setDob] = useState(me.date_of_birth || "");
  const [error, setError] = useState("");
  const [verify, setVerify] = useState(false);
  async function save(event) {
    event.preventDefault();
    try {
      if (!isAdult(dob)) throw new Error("You must be 18 or older to join.");
      await api("/auth/me", { method: "PUT", body: { date_of_birth: dob } });
      setVerify(true);
    } catch (err) {
      setError(err.message);
    }
  }
  if (verify) return <VerifyId onDone={onDone} />;
  return (
    <form className="card" onSubmit={save}>
      <h2>Confirm you are 18+</h2>
      <p className="muted">Discovery stays closed until we have an adult date of birth. It is never shown on your public profile.</p>
      <label>Date of birth</label>
      <input type="date" value={dob} onChange={(e) => setDob(e.target.value)} required />
      {error && <p className="error">{error}</p>}
      <button className="btn clay" style={{ marginTop: "1rem" }}>Continue</button>
    </form>
  );
}

function Discover({ setError, setNotice }) {
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState([]);
  const [recs, setRecs] = useState([]);
  const [ice, setIce] = useState("");
  const [loading, setLoading] = useState(true);
  const [verifiedOnly, setVerifiedOnly] = useState(false);

  async function search(event) {
    event?.preventDefault();
    setLoading(true);
    try {
      const data = await api("/discovery/search/members", { method: "POST", body: { query, verified_only: verifiedOnly } });
      setHits(data.hits || []);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    search();
    api(`/discovery/recommendations/members?verified_only=${verifiedOnly}`).then(setRecs).catch(() => {});
  }, [verifiedOnly]);

  async function like(publicId) {
    try {
      const result = await api("/discovery/likes", { method: "POST", body: { public_id: publicId } });
      setError("");
      setNotice(result.matched ? "It's a match. Open Matches to say hello." : "Like saved.");
    } catch (err) {
      setError(err.message);
    }
  }

  async function report(publicId) {
    try {
      await api("/reports", { method: "POST", body: { target_type: "member", target_id: publicId, reason: "inappropriate", also_block: true } });
      setHits((rows) => rows.filter((row) => row.public_id !== publicId));
      setNotice("Report sent and profile blocked.");
    } catch (err) {
      setError(err.message);
    }
  }

  async function suggest(publicId) {
    try {
      const data = await api("/ai/icebreaker", { method: "POST", body: { public_id: publicId } });
      setIce(data.icebreaker);
    } catch (err) {
      setError(err.message);
    }
  }

  const cards = hits.length ? hits : recs;
  return (
    <>
      <form className="card" onSubmit={search}>
        <h2>Discover</h2>
        <p className="muted">Sample members are loaded for this demo. Search uses the local database unless Algolia keys are set.</p>
        <div className="row">
          <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search values, interests, city" />
          <button className="btn">Search</button>
        </div>
        <label><input type="checkbox" checked={verifiedOnly} onChange={(e) => setVerifiedOnly(e.target.checked)} /> Verified only</label>
      </form>
      {ice && <p className="card">{ice}</p>}
      {loading && <p className="muted">Loading people…</p>}
      {!loading && !cards.length && <p className="card">No one matches yet. Try a broader search or finish your profile.</p>}
      <div className="grid two">
        {cards.map((person) => (
          <article className="card" key={person.public_id}>
            <h3>{person.display_name}{person.age ? `, ${person.age}` : ""}{person.verified ? " · Verified" : ""}</h3>
            <p className="muted">{[person.city, person.region].filter(Boolean).join(", ") || "City hidden"}</p>
            <p>{person.bio}</p>
            <div className="chips">{(person.values || []).map((value) => <span className="chip" key={value}>{value}</span>)}</div>
            <div className="row" style={{ marginTop: "0.8rem" }}>
              <button className="btn clay" onClick={() => like(person.public_id)}>Like</button>
              <button className="btn secondary" onClick={() => suggest(person.public_id)}>Icebreaker</button>
              <button className="btn secondary" onClick={() => report(person.public_id)}>Report</button>
            </div>
          </article>
        ))}
      </div>
    </>
  );
}

function Matches({ setError, setTab }) {
  const [matches, setMatches] = useState([]);
  const [loading, setLoading] = useState(true);
  const [verifiedOnly, setVerifiedOnly] = useState(false);
  useEffect(() => {
    api(`/discovery/matches?verified_only=${verifiedOnly}`).then(setMatches).catch((err) => setError(err.message)).finally(() => setLoading(false));
  }, [verifiedOnly]);
  return (
    <div className="grid two">
      <label className="card"><input type="checkbox" checked={verifiedOnly} onChange={(e) => setVerifiedOnly(e.target.checked)} /> Verified matches only</label>
      {loading && <p className="muted">Loading matches…</p>}
      {matches.map((person) => (
        <article className="card match" key={person.public_id}>
          <h3>{person.display_name}{person.verified ? " · Verified" : ""}</h3>
          <p>{person.bio}</p>
          <button className="btn secondary" onClick={() => setTab("chat")}>Message</button>
        </article>
      ))}
      {!matches.length && <p className="muted">No matches yet. Like someone who likes you back.</p>}
    </div>
  );
}

function Chat({ me, setError }) {
  const [conversations, setConversations] = useState([]);
  const [matches, setMatches] = useState([]);
  const [active, setActive] = useState(null);
  const [messages, setMessages] = useState([]);
  const [draft, setDraft] = useState("");

  useEffect(() => {
    api("/chat/conversations").then(setConversations).catch(() => {});
    api("/discovery/matches").then(setMatches).catch(() => {});
  }, []);

  async function openChat(userId) {
    setActive(userId);
    setMessages(await api(`/chat/messages?with_user_id=${userId}`));
  }

  async function send(event) {
    event.preventDefault();
    try {
      await api("/chat/messages", { method: "POST", body: { recipient_id: active, content: draft } });
      setDraft("");
      setMessages(await api(`/chat/messages?with_user_id=${active}`));
    } catch (err) {
      setError(err.message);
    }
  }

  const people = useMemo(() => {
    const map = new Map();
    matches.forEach((person) => map.set(person.user_id, person.display_name));
    conversations.forEach((row) => { if (!map.has(row.user_id)) map.set(row.user_id, row.public_id); });
    return [...map.entries()];
  }, [matches, conversations]);

  return (
    <div className="grid two">
      <div className="card">
        <h2>Conversations</h2>
        {!people.length && <p className="muted">No conversations yet. Match with someone, then say hello.</p>}
        {people.map(([id, label]) => (
          <button key={id} className="btn secondary" style={{ display: "block", width: "100%", marginBottom: 8 }} onClick={() => openChat(id)}>
            {label}
          </button>
        ))}
      </div>
      <div className="card">
        <h2>Chat</h2>
        {!active && <p className="muted">Choose a match to open a private conversation.</p>}
        <div className="chatlog">
          {messages.map((msg) => (
            <div key={msg.id} className={`bubble ${msg.sender_id === me.id ? "me" : ""}`}>{msg.content}</div>
          ))}
        </div>
        {active && !messages.length && <p className="muted">No messages yet. Start with something kind.</p>}
        {active && (
          <form className="row" onSubmit={send} style={{ marginTop: 12 }}>
            <input value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="Write a private message" />
            <button className="btn">Send</button>
          </form>
        )}
      </div>
    </div>
  );
}

function Community({ setError, setNotice }) {
  const [communities, setCommunities] = useState([]);
  const [active, setActive] = useState(null);
  const [posts, setPosts] = useState([]);
  const [name, setName] = useState("");
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");

  async function refresh() {
    setCommunities(await api("/communities"));
  }
  useEffect(() => { refresh().catch((err) => setError(err.message)); }, []);

  async function create(event) {
    event.preventDefault();
    await api("/communities", { method: "POST", body: { name, description: "A new circle", visibility: "public", is_online: true } });
    setName("");
    await refresh();
  }

  async function openCommunity(community) {
    setActive(community);
    await api(`/communities/${community.public_id}/join`, { method: "POST" });
    setPosts(await api(`/communities/${community.public_id}/posts`));
  }

  async function publish(event) {
    event.preventDefault();
    await api(`/communities/${active.public_id}/posts`, { method: "POST", body: { title, body } });
    setTitle("");
    setBody("");
    setPosts(await api(`/communities/${active.public_id}/posts`));
    setNotice("Post published.");
  }

  return (
    <>
      <form className="card" onSubmit={create}>
        <h2>Communities</h2>
        <div className="row">
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="New community name" />
          <button className="btn">Create</button>
        </div>
      </form>
      {!communities.length && <p className="card">No communities yet. Create the first circle.</p>}
      <div className="grid two">
        {communities.map((community) => (
          <article className="card" key={community.public_id}>
            <h3>{community.name}</h3>
            <p className="muted">{community.member_count} members</p>
            <p>{community.description}</p>
            <button className="btn secondary" onClick={() => openCommunity(community)}>Open</button>
          </article>
        ))}
      </div>
      {active && (
        <div className="card">
          <h3>{active.name} posts</h3>
          {!posts.length && <p className="muted">No posts yet. Share the first note.</p>}
          {posts.map((post) => (
            <article key={post.public_id}>
              <strong>{post.title}</strong>
              <p>{post.body}</p>
            </article>
          ))}
          <form onSubmit={publish}>
            <label>Title</label>
            <input value={title} onChange={(e) => setTitle(e.target.value)} />
            <label>Post</label>
            <textarea value={body} onChange={(e) => setBody(e.target.value)} />
            <button className="btn clay" style={{ marginTop: 8 }}>Publish</button>
          </form>
        </div>
      )}
    </>
  );
}

function Hub({ setError, setNotice }) {
  const [checkins, setCheckins] = useState([]);
  const [journal, setJournal] = useState([]);
  const [health, setHealth] = useState([]);
  const [content, setContent] = useState("");
  const [journalTitle, setJournalTitle] = useState("");
  const [journalBody, setJournalBody] = useState("");
  const [metric, setMetric] = useState("sleep");
  const [metricValue, setMetricValue] = useState("");
  const [prompt, setPrompt] = useState("");

  async function refresh() {
    setCheckins(await api("/relationships/checkins"));
    setJournal(await api("/spiritual/entries"));
    setHealth(await api("/health/logs"));
  }
  useEffect(() => {
    refresh().catch((err) => setError(err.message));
    api("/ai/checkin-prompt").then((data) => setPrompt(data.prompt)).catch(() => {});
  }, []);

  async function addCheckin(event) {
    event.preventDefault();
    await api("/relationships/checkins", { method: "POST", body: { content, type: "checkin" } });
    setContent("");
    await refresh();
    setNotice("Check-in saved.");
  }

  return (
    <div className="grid two">
      <form className="card" onSubmit={addCheckin}>
        <h2>Couples hub</h2>
        <p className="muted">{prompt}</p>
        <textarea value={content} onChange={(e) => setContent(e.target.value)} placeholder="Private check-in" />
        <button className="btn sage" style={{ marginTop: 8 }}>Save check-in</button>
        {checkins.map((item) => <p key={item.id}>{item.content}</p>)}
      </form>
      <div className="card">
        <h3>Journal</h3>
        <input value={journalTitle} onChange={(e) => setJournalTitle(e.target.value)} placeholder="Title" />
        <textarea value={journalBody} onChange={(e) => setJournalBody(e.target.value)} placeholder="Private entry" />
        <button className="btn secondary" type="button" onClick={async () => {
          await api("/spiritual/entries", { method: "POST", body: { title: journalTitle, content: journalBody } });
          setJournalTitle(""); setJournalBody(""); await refresh();
        }}>Save journal</button>
        {journal.map((item) => <p key={item.id}><strong>{item.title}</strong> {item.content}</p>)}
        <h3>Health logs</h3>
        <div className="row">
          <input value={metric} onChange={(e) => setMetric(e.target.value)} />
          <input value={metricValue} onChange={(e) => setMetricValue(e.target.value)} placeholder="Value" />
          <button className="btn secondary" type="button" onClick={async () => {
            await api("/health/logs", { method: "POST", body: { metric_type: metric, value: metricValue } });
            setMetricValue(""); await refresh();
          }}>Log</button>
        </div>
        {health.map((item) => <p key={item.id}>{item.metric_type}: {item.value}</p>)}
        <p className="muted">These stay private and are never sent to search or AI prompts.</p>
      </div>
    </div>
  );
}

function TwoFactorSettings() {
  const [status, setStatus] = useState(null);
  const [setup, setSetup] = useState(null);
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [codes, setCodes] = useState([]);
  const [message, setMessage] = useState("");
  useEffect(() => { api("/auth/2fa/status").then(setStatus).catch(() => {}); }, []);
  async function start() {
    setSetup(await api("/auth/2fa/setup", { method: "POST", body: {} }));
  }
  async function confirm() {
    const result = await api("/auth/2fa/confirm", { method: "POST", body: { code } });
    setCodes(result.recovery_codes || []);
    setStatus(await api("/auth/2fa/status"));
    setMessage("Two-factor authentication is on.");
  }
  async function disable() {
    await api("/auth/2fa/disable", { method: "POST", body: { password, code } });
    setStatus(await api("/auth/2fa/status"));
    setMessage("Two-factor authentication is off.");
  }
  async function regenerate() {
    const result = await api("/auth/2fa/recovery", { method: "POST", body: { password, code } });
    setCodes(result.recovery_codes || []);
  }
  return (
    <div className="card">
      <h3>Two-factor authentication</h3>
      <p className="muted">{status?.enabled ? "An authenticator app is required at sign-in." : "Add an authenticator app for sign-in."}</p>
      <p className="muted">{status?.email_codes_detail}</p>
      {message && <p className="notice">{message}</p>}
      {!status?.enabled && !setup && <button className="btn secondary" type="button" onClick={start}>Enable authenticator</button>}
      {setup && !status?.enabled && <>
        {setup.qr_data_url && <img src={setup.qr_data_url} alt="Authenticator QR code" width="160" height="160" />}
        <p className="muted">Key: {setup.secret}</p>
        <input value={code} onChange={(e) => setCode(e.target.value)} placeholder="Authenticator code" />
        <button className="btn clay" type="button" onClick={confirm}>Confirm authenticator</button>
      </>}
      {status?.enabled && <>
        <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="Password" />
        <input value={code} onChange={(e) => setCode(e.target.value)} placeholder="Authenticator code" />
        <div className="row">
          <button className="btn secondary" type="button" onClick={regenerate}>Regenerate recovery codes</button>
          {!status.required && <button className="btn secondary" type="button" onClick={disable}>Disable</button>}
        </div>
      </>}
      {codes.length > 0 && <p>Save these recovery codes: {codes.join(", ")}</p>}
    </div>
  );
}

function Profile({ me, onSaved, setError, setNotice }) {
  const [cities, setCities] = useState([]);
  const [form, setForm] = useState({
    display_name: "",
    bio: "",
    values: "",
    interests: "",
    relationship_intent: "long_term",
    city_id: "ann_arbor_mi",
    location_opt_in: true,
    discovery_opt_in: true,
    visibility: "discoverable",
    preferred_age_min: 21,
    preferred_age_max: 45,
  });
  const [status, setStatus] = useState("");

  useEffect(() => {
    api("/discovery/cities").then(setCities).catch(() => {});
    api("/discovery/profile").then((profile) => {
      setForm({
        ...profile,
        values: (profile.values || []).join(", "),
        interests: (profile.interests || []).join(", "),
      });
    }).catch(() => {
      setForm((current) => ({ ...current, display_name: me.full_name || "" }));
    });
    api("/verification/status").then((data) => setStatus(data.status)).catch(() => {});
  }, []);

  async function save(event) {
    event.preventDefault();
    try {
      await api("/discovery/profile", {
        method: "PUT",
        body: {
          display_name: form.display_name,
          bio: form.bio,
          values: splitList(form.values),
          interests: splitList(form.interests),
          relationship_intent: form.relationship_intent,
          city_id: form.city_id,
          location_opt_in: !!form.location_opt_in,
          discovery_opt_in: !!form.discovery_opt_in,
          visibility: form.discovery_opt_in ? "discoverable" : "hidden",
          preferred_age_min: Number(form.preferred_age_min || 18),
          preferred_age_max: Number(form.preferred_age_max || 99),
        },
      });
      setNotice("Profile saved.");
      await onSaved();
    } catch (err) {
      setError(err.message);
    }
  }

  async function upload(event) {
    const file = event.target.files?.[0];
    if (!file) return;
    const data = new FormData();
    data.append("file", file);
    await api("/media/profile-photo", { method: "POST", form: data });
  }

  return (
    <form className="card" onSubmit={save}>
      <h2>Your discovery profile</h2>
      <p className="muted">Signed in as {me.email}. Verification: {status || me.verification_status}</p>
      <label>Display name</label>
      <input value={form.display_name} onChange={(e) => setForm({ ...form, display_name: e.target.value })} />
      <label>Bio</label>
      <textarea value={form.bio || ""} onChange={(e) => setForm({ ...form, bio: e.target.value })} />
      <label>Values</label>
      <input value={form.values} onChange={(e) => setForm({ ...form, values: e.target.value })} />
      <label>Interests</label>
      <input value={form.interests} onChange={(e) => setForm({ ...form, interests: e.target.value })} />
      <label>Intent</label>
      <select value={form.relationship_intent} onChange={(e) => setForm({ ...form, relationship_intent: e.target.value })}>
        <option value="long_term">Long term</option>
        <option value="dating">Dating</option>
        <option value="friendship">Friendship</option>
        <option value="community">Community</option>
      </select>
      <label>City</label>
      <select value={form.city_id || ""} onChange={(e) => setForm({ ...form, city_id: e.target.value })}>
        {cities.map((city) => <option key={city.city_id} value={city.city_id}>{city.city}, {city.region}</option>)}
      </select>
      <label><input type="checkbox" checked={!!form.discovery_opt_in} onChange={(e) => setForm({ ...form, discovery_opt_in: e.target.checked })} /> Show me in discovery</label>
      <label>Photo</label>
      <input type="file" accept="image/*" onChange={upload} />
      <div className="row" style={{ marginTop: 12 }}>
        <button className="btn clay">Save profile</button>
        <VerifyId compact />
        <TwoFactorSettings />
      </div>
    </form>
  );
}

function AdminVerifications({ setError }) {
  const [rows, setRows] = useState([]);
  useEffect(() => {
    api("/admin/verifications").then(setRows).catch((err) => setError(err.message));
  }, []);
  return (
    <div className="card">
      <h2>Verification status</h2>
      {!rows.length && <p className="muted">No members yet.</p>}
      {rows.map((row) => (
        <p key={row.public_id}>{row.public_id}: {row.verification_status}</p>
      ))}
    </div>
  );
}

function AdminQueue({ setError }) {
  const [reports, setReports] = useState([]);
  useEffect(() => {
    api("/admin/reports").then(setReports).catch((err) => setError(err.message));
  }, []);
  async function resolve(id) {
    await api(`/admin/reports/${id}`, { method: "POST", body: { status: "resolved", hide_target: true } });
    setReports(await api("/admin/reports"));
  }
  return (
    <div className="card">
      <h2>Admin review queue</h2>
      {!reports.length && <p className="muted">The review queue is empty.</p>}
      {reports.map((report) => (
        <div key={report.id} className="row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
          <span>{report.source}: {report.target_type} {report.reason} ({report.status})</span>
          {report.status === "open" && <button className="btn secondary" onClick={() => resolve(report.id)}>Resolve</button>}
        </div>
      ))}
    </div>
  );
}
