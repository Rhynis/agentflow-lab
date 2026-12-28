from playwright.sync_api import sync_playwright
JS="""()=>{const bar=document.querySelector('.toolbar').getBoundingClientRect(), st=document.querySelector('#graph').getBoundingClientRect();
const d=[...document.querySelectorAll('#graph g.box')].filter(e=>e.getClientRects().length);
const r=d.map(e=>e.getBoundingClientRect());
return {cards:d.length, under:r.filter(b=>b.top<bar.bottom).length, off:r.filter(b=>b.right>st.right+1||b.bottom>st.bottom+1||b.left<st.left-1).length, w:Math.round(Math.min(...r.map(b=>b.width)))}}"""
POS="""()=>[...document.querySelectorAll('#graph g.box')].map(e=>e.getAttribute('transform')).join('|')"""
with sync_playwright() as p:
    b=p.chromium.launch()
    res={}
    for port,name in ((4319,"main"),(4318,"PR")):
        for w,h in ((1280,900),(600,800)):
            pg=b.new_page(viewport={"width":w,"height":h}); pg.goto(f"http://127.0.0.1:{port}/",wait_until="networkidle"); pg.wait_for_timeout(2500)
            res[(name,w,"6h")]=pg.evaluate(POS)
            pg.select_option("#window","all"); pg.wait_for_timeout(3000); pg.click("#fit"); pg.wait_for_timeout(600)
            print(name,f"{w}x{h}","all+fit",pg.evaluate(JS),pg.inner_text("#zl"))
            pg.screenshot(path=f"/private/tmp/claude-501/s/838841768884/scratchpad/shots59/real-{name}-{w}.png"); pg.close()
    for w in (1280,600): print("6h layout identical main vs PR at",w,":",res[("main",w,"6h")]==res[("PR",w,"6h")])
    b.close()
