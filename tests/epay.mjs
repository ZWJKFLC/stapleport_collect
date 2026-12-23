import { once } from 'node:events'
import { createInterface } from 'node:readline'
import { pathToFileURL } from 'node:url'
import { resolve } from 'node:path'

const { gateway } = await import(pathToFileURL(resolve('gateway.js')))
const { configuration } = await import(pathToFileURL(resolve('protocol.js')))
const config = configuration(process.env)
let fail = true
let callback = ''
const attempts = []
const app = gateway(config, {
  async createOrder({ channel, amount }) {
    attempts.push(channel)
    if (fail) {
      fail = false
      throw Error('Simulated outage')
    }
    return {
      id: 'fixture', channel, amount, network: config.network, symbol: config.type.toUpperCase(),
      address: '0x' + '1'.repeat(40), treasury: config.treasury, expiresAt: Date.now() + 600000
    }
  },
  async checkOrder() {
    return { status: 'paid', paid: true, paymentObserved: true }
  }
}, {
  async deliver(url) {
    callback = new URL(url).search.slice(1)
    return true
  }
})
app.server.listen(0, '127.0.0.1')
await once(app.server, 'listening')
console.log(app.server.address().port)
for await (const command of createInterface({ input: process.stdin })) {
  if (command !== 'tick') break
  await app.tick()
  console.log(JSON.stringify({ attempts, callback }))
}
await app.close()
