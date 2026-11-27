// ---------------------------------------------------------------------------
// Small helpers for the login token.
// The token is kept in localStorage so the user stays logged in after refresh.
// ---------------------------------------------------------------------------

const KEY = "pause_token"; // localStorage key

export const getToken = () => localStorage.getItem(KEY);
export const setToken = (token) => localStorage.setItem(KEY, token);
export const clearToken = () => localStorage.removeItem(KEY);

// Same as fetch(), but automatically attaches the login token.
// If the backend says 401 (not logged in / session invalid), we forget the
// token and send the user to the login page.
export async function authFetch(url, options = {}) {
  const res = await fetch(url, {
    ...options,
    headers: { ...(options.headers || {}), Authorization: `Bearer ${getToken()}` },
  });
  if (res.status === 401) {
    clearToken();
    window.location.href = "/auth";
  }
  return res;
}