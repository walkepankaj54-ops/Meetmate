document.addEventListener('DOMContentLoaded',()=>{
 const search=document.querySelector('#meeting-search'); const rows=[...document.querySelectorAll('#meeting-list tr[data-status]')]; let filter='all';
 function apply(){const q=(search?.value||'').toLowerCase();rows.forEach(r=>{r.hidden=!(r.innerText.toLowerCase().includes(q)&&(filter==='all'||r.dataset.status===filter));});}
 search?.addEventListener('input',apply);document.querySelectorAll('[data-filter]').forEach(b=>b.addEventListener('click',()=>{document.querySelectorAll('[data-filter]').forEach(x=>x.classList.remove('selected'));b.classList.add('selected');filter=b.dataset.filter;apply();}));
 document.querySelectorAll('[data-tab]').forEach(b=>b.addEventListener('click',()=>{document.querySelectorAll('[data-tab]').forEach(x=>x.classList.remove('active'));document.querySelectorAll('.tab-content').forEach(x=>x.classList.remove('active'));b.classList.add('active');document.querySelector('#tab-'+b.dataset.tab)?.classList.add('active');}));
 const file=document.querySelector('#audio');file?.addEventListener('change',()=>{document.querySelector('#file-name').textContent=file.files[0]?.name||'';});
 const copy=document.querySelector('#copy-email');copy?.addEventListener('click',async()=>{const el=document.querySelector('#email-text');const text=el.innerText;try{await navigator.clipboard.writeText(text);copy.textContent='Copied!';setTimeout(()=>copy.textContent='Copy',1600);}catch(e){copy.textContent='Select and copy';}});
});
