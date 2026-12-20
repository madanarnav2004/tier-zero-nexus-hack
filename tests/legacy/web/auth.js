// Session adapter only. No tokens, network, permissions or effect on routing.
export class MockGitHub {
  #session = null
  current() { return this.#session }
  signIn() { return this.#session = { login: 'demo-user', mock: true } }
  signOut() { this.#session = null }
}
