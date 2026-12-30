import { useEffect, useMemo, useState } from "react";
import {
  SafeAreaView, ScrollView, Text, TextInput, TouchableOpacity, View, StyleSheet,
} from "react-native";
import { StatusBar } from "expo-status-bar";
import { Linking } from "react-native";
import * as Notifications from "expo-notifications";
import * as SecureStore from "expo-secure-store";
import theme from "./theme";

const API = process.env.EXPO_PUBLIC_API_URL || "http://127.0.0.1:8000";

function apiPath(path) {
  if (path.startsWith("/api/") || path === "/api") return path;
  return `/api${path}`;
}

async function readBody(response) {
  const text = await response.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    throw new Error("The server returned an unreadable response. Please try again.");
  }
}

function errorMessage(data, response) {
  const detail = data?.detail || data?.error || response.statusText || "Request failed";
  return typeof detail === "string" ? detail : JSON.stringify(detail);
}

async function api(path, { method = "GET", body, token } = {}) {
  const headers = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body) headers["Content-Type"] = "application/json";
  const response = await fetch(`${API}${apiPath(path)}`, {
    method,
    headers,
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await readBody(response);
  if (!response.ok) throw new Error(errorMessage(data, response));
  return data;
}

export default function App() {
  const [token, setToken] = useState("");
  const [me, setMe] = useState(null);
  const [tab, setTab] = useState("discover");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [dob, setDob] = useState("");
  const [authMode, setAuthMode] = useState("login");
  const [challenge, setChallenge] = useState("");
  const [code, setCode] = useState("");
  const [remember, setRemember] = useState(false);
  const [setup, setSetup] = useState(null);
  const [recovery, setRecovery] = useState([]);
  const [verifyStep, setVerifyStep] = useState(false);
  const [verifiedOnly, setVerifiedOnly] = useState(false);
  const [verifyNote, setVerifyNote] = useState("");
  const [error, setError] = useState("");
  const [hits, setHits] = useState([]);
  const [matches, setMatches] = useState([]);
  const [communities, setCommunities] = useState([]);
  const [draft, setDraft] = useState("");
  const [active, setActive] = useState(null);
  const [messages, setMessages] = useState([]);
  const [checkin, setCheckin] = useState("");
  const [checkins, setCheckins] = useState([]);

  async function signIn() {
    setError("");
    try {
      const form = new URLSearchParams();
      form.set("username", email);
      form.set("password", password);
      const response = await fetch(`${API}/api/auth/token`, {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body: form,
      });
      const data = await readBody(response);
      if (!response.ok) throw new Error(errorMessage(data, response));
      if (data.two_factor_required || data.two_factor_setup_required) {
        setChallenge(data.challenge_token);
        if (data.two_factor_setup_required) {
          setSetup(await api("/auth/2fa/setup", { method: "POST", body: { challenge_token: data.challenge_token } }));
        }
        return;
      }
      await SecureStore.setItemAsync("pp_token", data.access_token);
      if (data.refresh_token) await SecureStore.setItemAsync("pp_refresh", data.refresh_token);
      setToken(data.access_token);
      setMe(await api("/auth/me", { token: data.access_token }));
    } catch (err) {
      setError(err.message);
    }
  }

  async function finishTwoFactor() {
    setError("");
    try {
      if (setup && !recovery.length) {
        const confirmed = await api("/auth/2fa/confirm", { method: "POST", body: { challenge_token: challenge, code } });
        setRecovery(confirmed.recovery_codes || []);
        if (confirmed.access_token) {
          await SecureStore.setItemAsync("pp_token", confirmed.access_token);
          setToken(confirmed.access_token);
        }
        return;
      }
      const response = await fetch(`${API}/api/auth/2fa/verify`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ challenge_token: challenge, code, remember_device: remember }),
      });
      const data = await readBody(response);
      if (!response.ok) throw new Error(errorMessage(data, response));
      await SecureStore.setItemAsync("pp_token", data.access_token);
      if (data.refresh_token) await SecureStore.setItemAsync("pp_refresh", data.refresh_token);
      setToken(data.access_token);
      setChallenge("");
      setMe(await api("/auth/me", { token: data.access_token }));
    } catch (err) {
      setError(err.message);
    }
  }

  async function signUp() {
    setError("");
    try {
      await api("/auth/register", { method: "POST", body: { email, password, full_name: fullName, date_of_birth: dob || null } });
      await signIn();
    } catch (err) {
      setError(err.message);
    }
  }

  async function exploreDemo() {
    setError("");
    try {
      const response = await fetch(`${API}/api/auth/demo`, { method: "POST" });
      const data = await readBody(response);
      if (!response.ok) throw new Error(errorMessage(data, response));
      await SecureStore.setItemAsync("pp_token", data.access_token);
      if (data.refresh_token) await SecureStore.setItemAsync("pp_refresh", data.refresh_token);
      setToken(data.access_token);
      setMe(await api("/auth/me", { token: data.access_token }));
    } catch (err) {
      setError(err.message);
    }
  }

  useEffect(() => {
    SecureStore.getItemAsync("pp_token").then((saved) => {
      if (saved) setToken(saved);
    }).catch(() => {});
  }, []);

  useEffect(() => {
    if (!token) return;
    api("/discovery/search/members", { method: "POST", body: { query: "", verified_only: verifiedOnly }, token }).then((data) => setHits(data.hits || [])).catch((err) => setError(err.message));
    api(`/discovery/matches?verified_only=${verifiedOnly}`, { token }).then(setMatches).catch(() => {});
    api("/communities", { token }).then(setCommunities).catch(() => {});
    api("/relationships/checkins", { token }).then(setCheckins).catch(() => {});
    Notifications.getExpoPushTokenAsync().then((result) => {
      api("/notifications/token", { method: "POST", body: { token: result.data }, token }).catch(() => {});
    }).catch(() => {});
  }, [token, verifiedOnly]);

  async function startVerification() {
    setVerifyNote("");
    try {
      const result = await api("/verification/start", { method: "POST", token });
      if (result.coming_soon) {
        setVerifyNote("ID verification is coming soon.");
        return;
      }
      if (result.hosted_flow_url) await Linking.openURL(result.hosted_flow_url);
      setVerifyNote("Verification started. Your badge appears after Persona confirms the check.");
    } catch (err) {
      setVerifyNote(err.message);
    }
  }

  const tabs = useMemo(() => ["discover", "matches", "chat", "groups", "hub", "me"], []);

  if (!me) {
    return (
      <SafeAreaView style={styles.screen}>
        <Text style={styles.title}>Path and Partner</Text>
        <Text style={styles.subtitle}>Values-based discovery, with a private couples hub.</Text>
        {authMode === "signup" && (
          <>
            <TextInput style={styles.input} placeholder="Name" placeholderTextColor={theme.mutedOnBlush} value={fullName} onChangeText={setFullName} />
            <TextInput style={styles.input} placeholder="Date of birth YYYY-MM-DD" placeholderTextColor={theme.mutedOnBlush} value={dob} onChangeText={setDob} />
          </>
        )}
        {!challenge && <>
        <TextInput style={styles.input} placeholder="Email" placeholderTextColor={theme.mutedOnBlush} autoCapitalize="none" value={email} onChangeText={setEmail} />
        <TextInput style={styles.input} placeholder="Password" placeholderTextColor={theme.mutedOnBlush} secureTextEntry value={password} onChangeText={setPassword} />
        </>}
        {challenge ? <>
          <Text style={styles.screenCopy}>{setup ? "Set up two-factor authentication" : "Enter your authenticator code"}</Text>
          {setup?.secret ? <Text style={styles.screenCopy}>Key: {setup.secret}</Text> : null}
          <TextInput style={styles.input} placeholder="Authenticator or recovery code" placeholderTextColor={theme.mutedOnBlush} value={code} onChangeText={setCode} />
          {!setup && (
            <TouchableOpacity style={styles.button} onPress={() => setRemember(!remember)}>
              <Text style={styles.buttonText}>{remember ? "This device will be remembered" : "Remember this device"}</Text>
            </TouchableOpacity>
          )}
          {recovery.length ? <Text style={styles.screenCopy}>Save these recovery codes: {recovery.join(", ")}</Text> : null}
        </> : null}
        {error ? <Text style={styles.error}>{error}</Text> : null}
        <TouchableOpacity style={styles.button} onPress={challenge ? (recovery.length ? async () => { setChallenge(""); setMe(await api("/auth/me", { token })); } : finishTwoFactor) : authMode === "signup" ? signUp : signIn}>
          <Text style={styles.buttonText}>{challenge ? "Verify code" : authMode === "signup" ? "Sign up" : "Sign in"}</Text>
        </TouchableOpacity>
        <TouchableOpacity style={styles.button} onPress={() => setAuthMode(authMode === "login" ? "signup" : "login")}>
          <Text style={styles.buttonText}>{authMode === "login" ? "Sign Up" : "Have an account?"}</Text>
        </TouchableOpacity>
        <TouchableOpacity style={styles.button} onPress={exploreDemo}>
          <Text style={styles.buttonText}>Explore demo</Text>
        </TouchableOpacity>
        <StatusBar style="light" />
      </SafeAreaView>
    );
  }

  if (!me.date_of_birth) {
    return (
      <SafeAreaView style={styles.screen}>
        <Text style={styles.title}>Confirm you are 18+</Text>
        <TextInput style={styles.input} placeholder="Date of birth YYYY-MM-DD" placeholderTextColor={theme.mutedOnBlush} value={dob} onChangeText={setDob} />
        {error ? <Text style={styles.error}>{error}</Text> : null}
        <TouchableOpacity style={styles.button} onPress={async () => {
          setError("");
          try {
            await api("/auth/me", { method: "PUT", body: { date_of_birth: dob }, token });
            setMe(await api("/auth/me", { token }));
            setVerifyStep(true);
          } catch (err) {
            setError(err.message);
          }
        }}>
          <Text style={styles.buttonText}>Continue</Text>
        </TouchableOpacity>
        <StatusBar style="light" />
      </SafeAreaView>
    );
  }

  if (verifyStep) {
    return (
      <SafeAreaView style={styles.screen}>
        <Text style={styles.title}>Verify your ID</Text>
        <Text style={styles.screenCopy}>Persona sandbox checks your ID. A verified badge shows after the check completes.</Text>
        {verifyNote ? <Text style={styles.error}>{verifyNote}</Text> : null}
        <TouchableOpacity style={styles.button} onPress={startVerification}>
          <Text style={styles.buttonText}>Verify your ID</Text>
        </TouchableOpacity>
        <TouchableOpacity style={styles.button} onPress={() => setVerifyStep(false)}>
          <Text style={styles.buttonText}>Skip for now</Text>
        </TouchableOpacity>
        <StatusBar style="light" />
      </SafeAreaView>
    );
  }

  return (
    <SafeAreaView style={styles.screen}>
      <ScrollView contentContainerStyle={styles.content}>
        {error ? <Text style={styles.error}>{error}</Text> : null}
        {tab === "discover" && (
          <TouchableOpacity style={styles.button} onPress={() => setVerifiedOnly(!verifiedOnly)}>
            <Text style={styles.buttonText}>{verifiedOnly ? "Showing verified only" : "Show verified only"}</Text>
          </TouchableOpacity>
        )}
        {tab === "discover" && hits.map((person) => (
          <View key={person.public_id} style={styles.card}>
            <Text style={styles.cardTitle}>{person.display_name}{person.verified ? " · Verified" : ""}</Text>
            <Text style={styles.copy}>{person.bio}</Text>
            <TouchableOpacity style={styles.button} onPress={() => api("/discovery/likes", { method: "POST", body: { public_id: person.public_id }, token })}>
              <Text style={styles.buttonText}>Like</Text>
            </TouchableOpacity>
          </View>
        ))}
        {tab === "matches" && matches.map((person) => (
          <TouchableOpacity key={person.public_id} style={[styles.card, styles.match]} onPress={() => { setActive(person.user_id); setTab("chat"); }}>
            <Text style={styles.cardTitle}>{person.display_name}{person.verified ? " · Verified" : ""}</Text>
          </TouchableOpacity>
        ))}
        {tab === "chat" && (
          <View style={styles.card}>
            {matches.map((person) => (
              <TouchableOpacity key={person.public_id} onPress={async () => {
                setActive(person.user_id);
                setMessages(await api(`/chat/messages?with_user_id=${person.user_id}`, { token }));
              }}>
                <Text style={styles.copy}>{person.display_name}</Text>
              </TouchableOpacity>
            ))}
            {messages.map((msg) => <Text key={msg.id} style={styles.copy}>{msg.content}</Text>)}
            <TextInput style={styles.input} value={draft} onChangeText={setDraft} placeholder="Message" placeholderTextColor={theme.mutedOnBlush} />
            <TouchableOpacity style={styles.button} onPress={async () => {
              await api("/chat/messages", { method: "POST", body: { recipient_id: active, content: draft }, token });
              setDraft("");
              setMessages(await api(`/chat/messages?with_user_id=${active}`, { token }));
            }}><Text style={styles.buttonText}>Send</Text></TouchableOpacity>
          </View>
        )}
        {tab === "groups" && communities.map((community) => (
          <View key={community.public_id} style={styles.card}>
            <Text style={styles.cardTitle}>{community.name}</Text>
            <Text style={styles.copy}>{community.description}</Text>
          </View>
        ))}
        {tab === "hub" && (
          <View style={styles.card}>
            <TextInput style={styles.input} value={checkin} onChangeText={setCheckin} placeholder="Private check-in" placeholderTextColor={theme.mutedOnBlush} />
            <TouchableOpacity style={styles.button} onPress={async () => {
              await api("/relationships/checkins", { method: "POST", body: { content: checkin, type: "checkin" }, token });
              setCheckin("");
              setCheckins(await api("/relationships/checkins", { token }));
            }}><Text style={styles.buttonText}>Save check-in</Text></TouchableOpacity>
            {checkins.map((item) => <Text key={item.id} style={styles.copy}>{item.content}</Text>)}
          </View>
        )}
        {tab === "me" && (
          <View style={styles.card}>
            <Text style={styles.copy}>{me.email}</Text>
            <Text style={styles.copy}>Verification: {me.verification_status}{me.verification_status === "verified" ? " · Verified" : ""}</Text>
            {verifyNote ? <Text style={styles.copy}>{verifyNote}</Text> : null}
            <TouchableOpacity style={styles.button} onPress={startVerification}>
              <Text style={styles.buttonText}>Verify your ID</Text>
            </TouchableOpacity>
            <TouchableOpacity style={styles.button} onPress={async () => {
              const started = await api("/auth/2fa/setup", { method: "POST", body: {}, token });
              setSetup(started);
              setVerifyNote(`Authenticator key: ${started.secret}`);
            }}>
              <Text style={styles.buttonText}>Enable authenticator</Text>
            </TouchableOpacity>
            {setup?.secret ? (
              <>
                <TextInput style={styles.input} placeholder="Authenticator code" placeholderTextColor={theme.mutedOnBlush} value={code} onChangeText={setCode} />
                <TouchableOpacity style={styles.button} onPress={async () => {
                  const confirmed = await api("/auth/2fa/confirm", { method: "POST", body: { code }, token });
                  setRecovery(confirmed.recovery_codes || []);
                  setVerifyNote(`Recovery codes: ${(confirmed.recovery_codes || []).join(", ")}`);
                }}>
                  <Text style={styles.buttonText}>Confirm authenticator</Text>
                </TouchableOpacity>
              </>
            ) : null}
          </View>
        )}
      </ScrollView>
      <View style={styles.nav}>
        {tabs.map((item) => (
          <TouchableOpacity key={item} onPress={() => setTab(item)}>
            <Text style={tab === item ? styles.active : styles.navText}>{item}</Text>
          </TouchableOpacity>
        ))}
      </View>
      <StatusBar style="light" />
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: theme.navy },
  content: { padding: 16, paddingBottom: 80 },
  title: { fontSize: 36, margin: 16, marginBottom: 4, fontWeight: "700", color: theme.white },
  subtitle: { marginHorizontal: 16, marginBottom: 12, color: theme.mutedOnDark },
  screenCopy: { marginHorizontal: 16, marginBottom: 8, color: theme.mutedOnDark },
  input: { backgroundColor: theme.white, color: theme.navy, borderRadius: 12, padding: 12, marginVertical: 6 },
  button: { backgroundColor: theme.roseFill, borderRadius: 999, padding: 12, marginTop: 8, alignItems: "center" },
  buttonText: { color: theme.white, fontWeight: "600" },
  card: { backgroundColor: theme.blush, borderRadius: 16, padding: 14, marginBottom: 10 },
  match: { borderWidth: 2, borderColor: theme.rose },
  cardTitle: { fontSize: 18, marginBottom: 4, color: theme.navy, fontWeight: "700" },
  copy: { color: theme.navy, marginBottom: 4 },
  error: { color: theme.dangerOnDark, margin: 12 },
  nav: { flexDirection: "row", justifyContent: "space-around", padding: 12, backgroundColor: theme.navyRaised },
  navText: { color: theme.mutedOnDark },
  active: { color: theme.rose, fontWeight: "700" },
});
