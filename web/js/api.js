// Small fetch wrapper with structured error handling.

export async function api(path, { method = "GET", body } = {}) {
  const options = { method, headers: {} };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, options);
  } catch (err) {
    const e = new Error("Cannot reach the Chess Arena server. Is it still running?");
    e.code = "network";
    throw e;
  }
  let data = null;
  const text = await response.text();
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }
  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    if (data) {
      if (typeof data.error === "string") message = data.error;
      else if (data.error && typeof data.error.message === "string") message = data.error.message;
      else if (typeof data.detail === "string") message = data.detail;
      else if (data.detail && typeof data.detail === "object" && data.detail.message) message = data.detail.message;
      else if (Array.isArray(data.detail) && data.detail.length && data.detail[0].msg) message = data.detail[0].msg;
    }
    const e = new Error(message);
    e.status = response.status;
    e.code = data && data.error && data.error.code ? data.error.code : "http_error";
    throw e;
  }
  return data;
}
