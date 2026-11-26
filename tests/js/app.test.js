const a = require(require("path").join(__dirname, "../../src/veritas/web/app.js"));
const assert = require("assert");
assert.strictEqual(a.esc('<img src=x onerror="alert(1)">'), "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;");
const h = a.mdToHtml("## Snapshot\nRevenue **rose** [E01][C2].\n- bullet <script>alert(1)</script> [E03]\n\n_Audit: x_");
assert(h.includes('<h2>Snapshot</h2>') && h.includes('data-id="E01"') && h.includes('data-id="C2"') && h.includes("<li>"));
assert(!h.includes("<script>") && h.includes("&lt;script&gt;"));
assert(!/onerror|<img/.test(a.mdToHtml('![x](y) <img src=x onerror=alert(1)>')) || a.mdToHtml('<img src=x onerror=alert(1)>').includes("&lt;img"));
assert.strictEqual(a.fmtMoney(0.0139), "$0.0139"); assert.strictEqual(a.fmtMoney(null), "n/a"); assert.strictEqual(a.fmtMoney(1), "$1.00");
console.log("js ok");
