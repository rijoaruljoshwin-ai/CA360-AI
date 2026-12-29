const {chromium}=require('playwright'),assert=require('node:assert/strict')
;(async()=>{
const b=await chromium.launch({executablePath:process.env.CHROMIUM_PATH,args:['--disable-gpu']})
const p=await b.newPage({viewport:{width:1340,height:900}}),errors=[]
p.setDefaultTimeout(4500);p.on('pageerror',e=>errors.push(e.message))
const desk=p.locator('.case-desk'),btn=name=>desk.getByRole('button',{name}),choose=p.getByLabel('Assistant client',{exact:true})
try{
 await p.goto('http://127.0.0.1:43168/app/assistant')
 await desk.locator('summary').click()
 await btn(/INV-003 · /).click()
 await desk.getByText(/Source row 4/).waitFor()
 if(!process.argv.includes('--restart')){
 await btn('Prepare request').click()
 await desk.getByPlaceholder('MAIL-001').fill('MAIL-304')
 assert.equal(await btn('Log sample reply').isEnabled(),false)
 await desk.getByRole('checkbox').check()
 await btn('Log sample reply').click()
 await desk.getByPlaceholder('CA-01').fill('CA-03')
 assert.equal(await btn('Accept response').isEnabled(),false)
 await desk.getByLabel(/Reason/).fill('Verified synthetic source row 4')
 await btn('Accept response').click()
 }
 await btn('Reopen case').waitFor()
 const [file]=await Promise.all([p.waitForEvent('download'),btn('Export case history').click()])
 const text=require('fs').readFileSync(await file.path(),'utf8')
 assert.match(text,/MAIL-304/);assert.match(text,/CA-03/);assert.match(text,/Source row 4/);assert.doesNotMatch(text,/INV-002/)
 await btn(/INV-002 · /).click(); await desk.getByText(/No events yet/).waitFor()
 await choose.selectOption('c3');await desk.locator('summary').click()
 await btn(/INV-422 · /).click();await desk.getByText(/₹800.00/).waitFor()
 assert.doesNotMatch(await desk.innerText(),/MAIL-304|INV-003/)
 assert.match(await p.locator('.ca-ask dl').innerText(),/₹7,400.00/)
 await p.getByLabel('Assistant month').selectOption('October')
 await desk.waitFor({state:'detached'})
 assert.deepEqual(errors,[])
 console.log('PASS case history, export, client, period, repeat sample',process.argv[2]||'initial')
} catch(e){console.log((await p.locator('body').innerText()).slice(0,1050),errors);throw e}
finally{await b.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
