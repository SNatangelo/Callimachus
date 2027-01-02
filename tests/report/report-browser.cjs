// Copyright (C) 2026 Stefano Natangelo
// SPDX-License-Identifier: AGPL-3.0-only
// Execute the report's unchanged entry point in a local Chromium browser.
// Set REPORT_TEST_BROWSER when Chromium is outside the standard installation paths.
const fs = require("node:fs");
const path = require("node:path");
const {spawn, spawnSync} = require("node:child_process");
const {pathToFileURL} = require("node:url");
const root = path.resolve(__dirname, "../..");
const assets = path.join(root, "core/report/human/assets");

function browserPath() {
  if (process.env.REPORT_TEST_BROWSER) return process.env.REPORT_TEST_BROWSER;
  const candidates = process.platform === "win32"
    ? [path.join(process.env.ProgramFiles, "Google/Chrome/Application/chrome.exe"),
       path.join(process.env["ProgramFiles(x86)"], "Microsoft/Edge/Application/msedge.exe")]
    : process.platform === "darwin" ? ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
       "/Applications/Chromium.app/Contents/MacOS/Chromium"] : ["/usr/bin/chromium","/usr/bin/google-chrome","/usr/bin/chromium-browser"];
  const browser = candidates.find(file => fs.existsSync(file));
  if (!browser) throw Error("Set REPORT_TEST_BROWSER to the local Chrome, Edge or Chromium executable.");
  return browser;
}

function reportState(locale, projection) {
  const read = file => JSON.parse(fs.readFileSync(path.join(assets,file),"utf8"));
  return {initial_locale:locale, initial_theme:"callimachus", projection:{overview:{},claims:[],sources:[],pairs:[],attention:[],...projection},
    catalog:{locales:{[locale]:read("locales/"+locale+".json")},themes:{callimachus:read("themes/callimachus.json")}}};
}

function runReport(state, route, inspect, argument = null) {
  const parent = path.join(root, ".test-tmp");
  fs.mkdirSync(parent, {recursive:true});
  const dir = fs.mkdtempSync(path.join(parent, "report-browser-"));
  try {
    const source = fs.readFileSync(path.join(assets,"app.js"),"utf8");
    const css = ["app.css","sidebar.css"].map(file=>fs.readFileSync(path.join(assets,file),"utf8")).join("\n");
    const json = value => JSON.stringify(value).replaceAll("<","\\u003c");
    const script = `(async () => {
      try {
        const result = await (${inspect.toString()})(${json(argument)});
        document.body.textContent = "REPORT_RESULT=" + btoa(unescape(encodeURIComponent(JSON.stringify(result))));
      } catch (error) { document.body.textContent = "REPORT_ERROR=" + error.stack; }
    })();`;
    const file = path.join(dir,"report.html");
    fs.writeFileSync(file,`<!doctype html><meta charset="utf-8"><style>${css}</style><div id="cv-app"></div>
      <script id="cv-data" type="application/json">${json(state)}</script><script>${source}</script><script>${script}</script>`);
    const args=["--headless","--disable-gpu","--disable-background-networking","--disable-extensions","--no-first-run",
      "--disable-component-update","--no-default-browser-check","--window-size=440,900","--virtual-time-budget=1500",
      "--user-data-dir="+path.join(dir,"profile"),"--dump-dom",pathToFileURL(file).href+route];
    // Headless Chrome needs 2-4 s idle but more than 25 s on a saturated machine; the limit only catches a hung browser.
    const child=spawnSync(browserPath(),args,{encoding:"utf8",timeout:90000,maxBuffer:8*1024*1024,windowsHide:true});
    if (child.error) throw child.error;
    const value=child.stdout.match(/<body[^>]*>REPORT_RESULT=([A-Za-z0-9+/=]+)<\/body>/);
    if (!value) throw Error("Browser report check failed: " + (child.stdout.match(/<body[^>]*>REPORT_ERROR=([\s\S]*?)<\/body>/)?.[1] || [child.status, child.signal, child.stderr.slice(0,600),child.stderr.slice(600).slice(-600),child.stdout.slice(-380)].join(" ")));
    return JSON.parse(Buffer.from(value[1],"base64").toString("utf8"));
  } finally {
    fs.rmSync(dir,{recursive:true,force:true,maxRetries:5,retryDelay:50});
  }
}

async function runInteractiveReport(state, route, viewport, inspect) {
  const parent = path.join(root, ".test-tmp");
  fs.mkdirSync(parent, {recursive:true});
  const dir = fs.mkdtempSync(path.join(parent, "report-interactive-"));
  const profile = path.join(dir, "profile");
  fs.mkdirSync(profile);
  const source = fs.readFileSync(path.join(assets,"app.js"),"utf8");
  const css = ["app.css","sidebar.css"].map(file=>fs.readFileSync(path.join(assets,file),"utf8")).join("\n");
  const json = value => JSON.stringify(value).replaceAll("<","\\u003c");
  const file = path.join(dir,"report.html");
  fs.writeFileSync(file,`<!doctype html><meta charset="utf-8"><style>${css}</style><div id="cv-app"></div>
    <script id="cv-data" type="application/json">${json(state)}</script><script>${source}</script>`);

  const child = spawn(browserPath(), ["--headless","--disable-gpu","--disable-background-networking","--disable-extensions","--no-first-run",
    "--disable-component-update","--no-default-browser-check","--remote-allow-origins=*","--remote-debugging-port=0",
    "--window-size="+viewport.width+","+viewport.height,"--user-data-dir="+profile,"about:blank"], {stdio:"ignore",windowsHide:true});
  const exited = new Promise(resolve => child.once("exit", resolve));
  let socket = null;
  let send = null;
  const withTimeout = (promise, milliseconds, message) => new Promise((resolve,reject) => {
    const timer = setTimeout(()=>reject(Error(message)),milliseconds);
    promise.then(value=>{clearTimeout(timer);resolve(value)},error=>{clearTimeout(timer);reject(error)});
  });
  try {
    const activePortPath = path.join(profile,"DevToolsActivePort");
    const deadline = Date.now() + 10000;
    let port;
    while (Date.now() < deadline) {
      if (child.exitCode !== null) throw Error(`Browser exited before DevTools started (${child.exitCode}).`);
      try { port = Number(fs.readFileSync(activePortPath,"utf8").split(/\r?\n/,1)[0]); if (port) break; }
      catch {}
      await new Promise(resolve => setTimeout(resolve,50));
    }
    if (!port) throw Error("Browser DevTools did not start.");
    const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`,{signal:AbortSignal.timeout(3000)})).json();
    const page = targets.find(target => target.type === "page");
    if (!page) throw Error("Browser did not expose a page target.");
    socket = new WebSocket(page.webSocketDebuggerUrl);
    await withTimeout(new Promise((resolve,reject) => {
      socket.addEventListener("open",resolve,{once:true});
      socket.addEventListener("error",reject,{once:true});
    }),5000,"Browser DevTools socket did not open.");
    let nextId = 0;
    const pending = new Map();
    socket.addEventListener("message", event => {
      const message = JSON.parse(event.data);
      if (!message.id) return;
      const task = pending.get(message.id);
      if (!task) return;
      pending.delete(message.id);
      clearTimeout(task.timer);
      if (message.error) task.reject(Error(message.error.message));
      else task.resolve(message.result || {});
    });
    send = (method, params = {}) => new Promise((resolve,reject) => {
      const id = ++nextId;
      const timer = setTimeout(()=>{pending.delete(id);reject(Error(`Browser DevTools timed out on ${method}.`));},5000);
      pending.set(id,{resolve,reject,timer});
      socket.send(JSON.stringify({id,method,params}));
    });
    await send("Page.enable");
    await send("Runtime.enable");
    await send("Emulation.setDeviceMetricsOverride", {width:viewport.width,height:viewport.height,deviceScaleFactor:1,mobile:false});
    let loadedResolve;
    const loaded = new Promise(resolve => { loadedResolve = resolve; });
    const onLoaded = event => {
      if (JSON.parse(event.data).method === "Page.loadEventFired") {
        socket.removeEventListener("message",onLoaded);
        loadedResolve();
      }
    };
    socket.addEventListener("message",onLoaded);
    await send("Page.navigate",{url:pathToFileURL(file).href+route});
    await withTimeout(loaded,10000,"Report page did not load.");

    const evaluate = async expression => {
      const result = await send("Runtime.evaluate",{expression,awaitPromise:true,returnByValue:true});
      if (result.exceptionDetails) throw Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
      return result.result?.value;
    };
    const pointFor = async selector => evaluate(`(()=>{const node=document.querySelector(${JSON.stringify(selector)});if(!node)throw Error("Missing element: "+${JSON.stringify(selector)});const r=node.getBoundingClientRect();return {x:r.left+r.width/2,y:r.top+r.height/2,left:r.left,right:r.right,top:r.top,bottom:r.bottom}})()`);
    const mouse = (type,x,y,button="left",buttons=0) => send("Input.dispatchMouseEvent",{type,x,y,button,buttons,clickCount:1});
    const api = {
      evaluate,
      async click(selector) {
        const point = await pointFor(selector);
        await mouse("mousePressed",point.x,point.y,"left",1);
        await mouse("mouseReleased",point.x,point.y,"left",0);
      },
      async dragLeftEdge(selector,delta) {
        const point = await pointFor(selector);
        const x = point.left + 8, y = point.y;
        await mouse("mousePressed",x,y,"left",1);
        await mouse("mouseMoved",x-delta,y,"left",1);
        await mouse("mouseReleased",x-delta,y,"left",0);
      },
      async pointerDown(selector) {
        const point = await pointFor(selector);
        await mouse("mousePressed",point.left+8,point.y,"left",1);
      },
      async releasePointer(selector) {
        const point = await pointFor(selector);
        await mouse("mouseReleased",point.left+8,point.y,"left",0);
      },
      async key(selector,key) {
        await evaluate(`document.querySelector(${JSON.stringify(selector)}).focus()`);
        await send("Input.dispatchKeyEvent",{type:"rawKeyDown",key,code:key});
        await send("Input.dispatchKeyEvent",{type:"keyUp",key,code:key});
      },
      async navigate(hash) {
        await evaluate(`new Promise(resolve=>{window.addEventListener("hashchange",resolve,{once:true});location.hash=${JSON.stringify(hash)}})`);
      },
      async resize(width,height=viewport.height) {
        await send("Emulation.setDeviceMetricsOverride",{width,height,deviceScaleFactor:1,mobile:false});
        await new Promise(resolve=>setTimeout(resolve,100));
      },
      async media(media) {
        await send("Emulation.setEmulatedMedia", {media});
      },
    };
    return await inspect(api);
  } finally {
    if (socket?.readyState === WebSocket.OPEN) {
      try { socket.send(JSON.stringify({id:0,method:"Browser.close",params:{}})); } catch {}
      socket.close();
    }
    if (child.exitCode === null) {
      await Promise.race([exited,new Promise(resolve=>setTimeout(resolve,1500))]);
      if (child.exitCode === null) child.kill();
      await Promise.race([exited,new Promise(resolve=>setTimeout(resolve,1000))]);
    }
    const cleanupRoot = fs.realpathSync(parent);
    const cleanupTarget = fs.realpathSync(dir);
    if (!cleanupTarget.startsWith(cleanupRoot + path.sep)) throw Error("Report browser cleanup escaped its task directory.");
    // Chromium children can release Windows profile handles after its parent exits.
    await new Promise(resolve=>setTimeout(resolve,200));
    fs.rmSync(cleanupTarget,{recursive:true,force:true,maxRetries:12,retryDelay:100});
  }
}

// Capture what each source row actually opens, before the next row replaces the drawer.
function inspectSources(state, route, metricLabel = null) {
  return runReport(state,route,async label => {
    let metricText = "";
    if (label) {
      const metric = [...document.querySelectorAll(".cv-metric-link")].find(node=>node.textContent.includes(label));
      metricText = metric.textContent;
      const routed = new Promise(resolve => window.addEventListener("hashchange",resolve,{once:true}));
      metric.click();
      await routed;
    }
    const table = document.querySelector("#chapter-sources table");
    const headers = [...table.tHead.rows[0].cells].map(cell=>cell.textContent);
    const payload = JSON.parse(document.getElementById("cv-data").textContent);
    const integrityLabel = payload.catalog.locales[payload.initial_locale].messages["field.bibliographic_integrity_status"];
    const rows = [...table.tBodies[0].rows].map(row=>{
      const cells=[...row.cells].map(cell=>cell.textContent);
      row.click();
      const drawer=document.querySelector('[role="dialog"]:not([hidden])');
      const checks = [...drawer.querySelectorAll("dt")].find(term=>term.textContent === integrityLabel)?.closest("details");
      const links=[...drawer.querySelectorAll("a")].map(link=>({href:link.getAttribute("href"),rel:link.rel,target:link.target,text:link.textContent}));
      const result={cells,text:row.textContent,drawer:drawer.textContent,links,integrity:checks?.textContent,integrityImages:checks?.querySelectorAll("img").length};
      drawer.querySelector(".cv-drawer-header button").click();
      return result;
    });
    return {rows,headers,route:location.hash,metricText};
  },metricLabel);
}

module.exports={reportState,runReport,runInteractiveReport,inspectSources};
