'use strict';
const $ = q => document.querySelector(q), $$ = q => [...document.querySelectorAll(q)];
const dashboardData=JSON.parse($('#data').textContent);
const esc=x=>String(x??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'","&#39;");
const ic=name=>`<svg class="icon" aria-hidden="true"><use href="#i${name}"/></svg>`;
const num=x=>Number.isFinite(x)?x.toLocaleString('en-US'):'—';
const fmt=v=>Number.isFinite(v)?String(+v.toPrecision(5)):'—';
const section=(title,extra='')=>`<div class="panelTitle"><h2>${title}</h2>${extra}</div>`;
const table=(cols,body)=>`<div class="scroll"><table><thead><tr>${cols.map(k=>`<th>${k}</th>`).join('')}</tr></thead><tbody>${body}</tbody></table></div>`;
