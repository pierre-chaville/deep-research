// One fetch helper for every view: relative /api URLs, and the server's `detail` message
// when it is a string, otherwise a generic one.
async function request(path, options, fallback) {
  let response
  try {
    response = await fetch(path, options)
  } catch {
    throw new Error('Could not reach the API. Check that the backend is running.')
  }
  let data = null
  try {
    data = await response.json()
  } catch {
    // A non-JSON body: fall through to the generic message.
  }
  if (!response.ok) {
    throw new Error(typeof data?.detail === 'string' ? data.detail : `${fallback} (HTTP ${response.status})`)
  }
  return data
}

export function getJson(path, fallback = 'The request failed.') {
  return request(path, undefined, fallback)
}

// Writes (starting, stopping or scoring a run). The API accepts them only from this computer
// and only with this header, which another website cannot send without a CORS preflight.
export function postJson(path, body = {}, fallback = 'The request failed.') {
  return request(
    path,
    { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Gene-Research-Request': '1' }, body: JSON.stringify(body) },
    fallback,
  )
}
