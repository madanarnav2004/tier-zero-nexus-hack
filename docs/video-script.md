Nexus Auto decides which model. Tier Zero decides whether you need one.

**0:00–0:25 · The problem**

*Say the opening line over the race. Show the pickup desk and the literal table in `shop/pickup.py`.*

Lots of AI calls in real apps don’t need a model. This one turns an order phase into a label like “Ready for pickup.” It’s a dictionary lookup, but the app pays for a model call and waits for the answer every time. Tier Zero is for developers who want to stop paying for those calls.

**0:25–0:55 · How we used Nexus**

*Show the race copy and the matching browser assertions in `tests/dashboard.cjs`. Keep account evidence in the private submission.*

We used Codex running on Fireworks Nexus, with Nexus Auto, for this part of the dashboard. It wrote the race labels and the tests that check them on desktop and phone. It was good at keeping the words on screen and the browser checks in sync.

Nexus Auto is Fireworks’ router. Tier Zero sits in front of it. The app calls Auto, so whatever model Auto picks is the one our code has to match.

**0:55–2:00 · The real run**

*Paste the public Needle Studio URL, click Scan, then Connect. Show the lookup and the base URL. Click Get label in Needle Studio.*

It found one call and the exact table it’s reading from. We built this little pickup desk to exercise the one pattern V0 recognizes. All we changed in the app was the base URL.

*Show Compare filling, then the race and Details. Read the percentage only while the matching result is visible.*

Twenty real Nexus calls. Tier Zero computed the same answers in code. Twenty out of twenty matched.

On this call site, that’s a 96.2 percent reduction at Fireworks list price. That’s mostly the sampling rule. The second lane keeps the cost of one call in twenty. Both lanes use the same log.

*Click Turn on. Show the live counters, then the code timings and the sampled request in Details.*

Now code answers in under a millisecond. One in twenty still goes to the model to check we’re right. If they disagree, the whole call site goes back to the model.

*Show the gate label.*

We used twenty comparisons here. Our planned launch gate is five hundred over seven days.

**2:00–2:30 · Favorite Nexus feature**

*Show `model="auto"` in the pickup function, then the returned model and usage in Details. Finish on the race.*

My favorite feature about Fireworks Nexus is Auto. The app asks for Auto with one model string. The response tells us which model actually ran. That’s how we know which list price to use for those tokens. You can follow the number on the screen all the way back to that response.

Nexus Auto decides which model. Tier Zero decides whether you need one.
