// One fetch helper for every view: relative /api URLs, and the server's `detail` message
// when it is a string, otherwise a generic one.
export async function getJson(path, fallback = 'The request failed.') {
  let response
  try {
    response = await fetch(path)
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
