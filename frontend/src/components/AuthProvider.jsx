import { useCallback, useContext, useEffect, useRef, useState, createContext } from "react";
import { fetchMe, fetchOptions, logoutAccount } from "../api.js";
import { clearSession, getToken, setSession, subscribeAuth } from "../auth.js";
import AuthDialog from "./AuthDialog.jsx";

const AuthContext = createContext(null);

const signedOut = {
  user: null,
  notice: "",
  openSignIn: () => {},
  signOut: async () => {},
};

export function useAuth() {
  return useContext(AuthContext) || signedOut;
}

export default function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [authReady, setAuthReady] = useState(() => !getToken());
  const [dialogOpen, setDialogOpen] = useState(false);
  const [dialogMode, setDialogMode] = useState("sign-in");
  const [notice, setNotice] = useState("");
  const [demoMode, setDemoMode] = useState(false);
  const pending = useRef(null);

  useEffect(() => {
    if (!dialogOpen) return undefined;
    let active = true;
    fetchOptions().then((result) => {
      if (active && result?.ok) setDemoMode(result.options?.demo_mode === true);
    }).catch(() => {});
    return () => {
      active = false;
    };
  }, [dialogOpen]);

  useEffect(() => subscribeAuth((event) => {
    if (event.type !== "cleared") return;
    setUser(null);
    if (event.message) {
      setNotice(event.message);
      setDialogOpen(true);
    }
  }), []);

  useEffect(() => {
    if (!getToken()) {
      setAuthReady(true);
      return undefined;
    }
    let active = true;
    Promise.resolve(fetchMe()).then((result) => {
      if (active && result?.ok && result.data?.email) setUser(result.data);
    }).catch(() => {}).finally(() => {
      if (active) setAuthReady(true);
    });
    return () => {
      active = false;
    };
  }, []);

  const closeSignIn = useCallback(() => {
    pending.current = null;
    setDialogOpen(false);
    setNotice("");
  }, []);

  const openSignIn = useCallback((after, initialNotice = "", initialMode = "sign-in") => {
    pending.current = typeof after === "function" ? after : null;
    setNotice(initialNotice || "");
    setDialogMode(initialMode || "sign-in");
    setDialogOpen(true);
  }, []);

  const completeSignIn = useCallback((session) => {
    setSession(session.token);
    setUser(session.user);
    setAuthReady(true);
    setNotice("");
    setDialogOpen(false);
    const next = pending.current;
    pending.current = null;
    next?.(session.user);
  }, []);

  const signOut = useCallback(async () => {
    try {
      await logoutAccount();
    } finally {
      clearSession("");
      setUser(null);
      setNotice("");
      setDialogOpen(false);
    }
  }, []);

  return (
    <AuthContext.Provider value={{ user, authReady, notice, openSignIn, signOut }}>
      <div inert={dialogOpen || undefined}>{children}</div>
      {notice && !dialogOpen && (
        <p role="status" className="sr-only">{notice}</p>
      )}
      <AuthDialog
        open={dialogOpen}
        notice={notice}
        demoMode={demoMode}
        initialMode={dialogMode}
        onClose={closeSignIn}
        onAuthenticated={completeSignIn}
      />
    </AuthContext.Provider>
  );
}
