/* Original vector elements for the offline mockup. No shipped game textures. */
(function(root){
'use strict';
const paths={
  economy:'M3 8h14v13H3zM3 13h14M9 8V6a2 2 0 0 1 2-2h5M14 17l2-3.8 4.3-.5-3.1-2.9L18 6l-3.8 1.9L11 6l.4 3.8L9 12.7l3.4.5Z',
  signals:'M4 22V3m0 1c4-5 10 5 16 0l-2 5 2 5c-7 5-10-5-16 0M10 4l5 11M15 6l-5 7',
  coal:'M2 8h20l-2 10H4zM4 8l3-4 3 2 4-4 6 6M4 12h17M6 20a1.5 1.5 0 1 0 3 0 1.5 1.5 0 0 0-3 0Zm9 0a1.5 1.5 0 1 0 3 0 1.5 1.5 0 0 0-3 0Z',
  luck:'M3 7l9-5 9 5v10l-9 5-9-5zM3 7l9 5 9-5M12 12v10M12 7h.1M6 11l.1.1M9 16h.1M15 16h.1M18 11h.1M18 15h.1M15 12h.1',
  close:'M5 5l14 14M19 5L5 19',add:'M5 12h14M12 5v14',remove:'M5 12h14',
  up:'M5 15l7-7 7 7',down:'M5 9l7 7 7-7',right:'M9 5l7 7-7 7',left:'M15 5l-7 7 7 7',
  save:'M4 3h13l4 4v14H3V3zM7 3v6h9V3M7 20v-7h10v7',
  check:'M3.5 12L9 17.5 20.5 6',search:'M16 9.5a6.5 6.5 0 1 1-13 0a6.5 6.5 0 0 1 13 0ZM14.5 14.5l6 6',
  trash:'M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7M14 10v7',
  edit:'M15 5l4 4m-16 12 5-1L21 7a2 2 0 0 0-4-4L4 16Z',
  shuffle:'M3 6h2c6 0 7 12 14 12h2m-3-3 3 3-3 3M3 18h3c1.5 0 3-1.6 4-3M14 8q1.5-2 4-2h3m-3-3 3 3-3 3',
  anchor:'M12 8a3 3 0 1 0 0-6 3 3 0 1 0 0 6ZM12 8v13M8 11h8M3 14q1 6 9 7 7-1 9-7M3 18v-4l4 1m10 0 4-1v4',
  info:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM11.9 7.4h.2M11 11h1v5h1',
  layers:'M2 8l10-5 10 5-10 5L2 8Zm0 4 10 5 10-5M2 16l10 5 10-5',
  book:'M5 3h14v18H5zM8 3V1M16 3V1M8 8h8M8 12h6M8 16h4',
  menu:'M4 6h16M4 12h16M4 18h16',
  export:'M12 2v13m-5-5 5 5 5-5M4 15v6h16v-6',
  import:'M12 15V2m-5 5 5-5 5 5M4 15v6h16v-6',
  undo:'M3 10l5-5M3 10l5 5M4 10h10a6 6 0 0 1 0 12h-3',
  play:'M6 3l15 9-15 9z',clock:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 7v5l4 2',
  sort:'M7 21V3L3 7M7 3l4 4m6-4v18l-4-4m4 4 4-4',forward:'M3 12h17m-6-6 6 6-6 6',
  eye:'M2 12q10-15 20 0-10 15-20 0ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0Z',
  more:'M5 12h.1M12 12h.1M19 12h.1', lock:'M5 10h14v10H5zM8 10V7a4 4 0 0 1 8 0v3',
  sliders:'M3 5h6m4 0h8M3 12h11m4 0h3M3 19h3m4 0h11M13 5a2 2 0 1 1-4 0 2 2 0 1 1 4 0Zm5 7a2 2 0 1 1-4 0 2 2 0 1 1 4 0Zm-8 7a2 2 0 1 1-4 0 2 2 0 1 1 4 0Z',
  move:'M12 2v20M2 12h20M8 6l4-4 4 4M8 18l4 4 4-4M6 8l-4 4 4 4m12-8 4 4-4 4'
};
function icon(name,size=18,cls=''){
 return `<svg class="ico ${cls}" aria-hidden="true" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="${name==='more'?3.8:1.8}"><path d="${paths[name]}"/></svg>`;
}
function use(id,box,cls=''){
 return `<svg class="${cls}" aria-hidden="true" viewBox="${box}" preserveAspectRatio="none"><use href="#${id}"/></svg>`;
}
const flags={
 de:`<rect width="120" height="75" fill="#da1823"/><path d="M0 36h120M54 0v75" stroke="#ece2cd" stroke-width="15"/><path d="M0 36h120M54 0v75" stroke="#161d23" stroke-width="11"/><path d="M0 36h120M54 0v75" stroke="#c5c9bd" stroke-width="4"/><path d="M0 36h120M54 0v75" stroke="#191d21" stroke-width="2"/><circle cx="54" cy="36" r="12" fill="#e8ded0" stroke="#1d1d20" stroke-width="2"/><path transform="translate(15.6 7.2) scale(.8)" d="M41 24h14l-3 8 8-3v14l-8-3 3 8H41l3-8-8 3V29l8 3Z" fill="#17222e"/>`,
 gb:`<rect width="120" height="75" fill="#0a2856"/><path d="M0 0l120 75M120 0L0 75" stroke="#f1ede1" stroke-width="15"/><path stroke="#bf1d24" stroke-width="5" d="M0 1l54 34M120 74L66 40M118 0L63 34M3 75l55-34"/><path d="M0 37h120M60 0v75" stroke="#f7f4e8" stroke-width="24"/><path d="M0 37h120M60 0v75" stroke="#b51c25" stroke-width="14"/>`,
 us:`<rect width="120" height="75" fill="#eeeae2"/><path d="M0 3h120M0 14h120M0 25h120M0 36h120M0 47h120M0 58h120M0 69h120" stroke="#bc2430" stroke-width="6"/><path fill="#0f3166" d="M0 0h56v39H0z"/><path fill="url(#usStars)" d="M0 0h56v39H0z"/>`,
 jp:'<rect width="120" height="75" fill="#fff8ed"/><circle cx="52" cy="37" r="21" fill="#c91330"/>',
 fr:'<rect width="120" height="75" fill="#f9f7e8"/><path fill="#0d4286" d="M0 0h40v75H0z"/><path fill="#e02730" d="M80 0h40v75H80z"/>',
 it:'<rect width="120" height="75" fill="#fef9ec"/><path fill="#007457" d="M0 0h40v75H0z"/><path fill="#cb292c" d="M80 0h40v75H80z"/><path fill="#bd1e2a" stroke="#28578d" stroke-width="2" d="M50 25h20v16Q60 53 50 41z"/><path d="M50 33h20M60 25v21" stroke="#fff" stroke-width="3"/>',
 pan:`<rect width="120" height="75" fill="#29546f"/><circle cx="53" cy="38" r="21" fill="#0c354b" stroke="#e8c379" stroke-width="2"/><path d="M44 21l13 7-6 6 6 2 9 1-4 10-9 9-1-13-6-9-6-3z" fill="#f8cf80"/>`,
 any:'<rect width="120" height="75" fill="#13506a"/><path d="M0 0l47 37-47 38m46-75 47 37-47 38" fill="none" stroke="#5aafbf" stroke-width="13"/>'
};
const profiles={
 sch:['M1 31h20l5 2h143l-6 6H7zM20 32v-4h8v4m3 0v-7h9v7m83 0v-6h9v6m5 0v-3h9v3M41 33v-5h5v-6h4v-8h3v3h4v-5h4v9h2v-7h4v10h6v-5h9v5h3v-5h2v-5h7v8h5v-3h4V9h5v6h4v6h3v5h5v7z','M3 28h19M11 25h22M130 26h20m-5 3h13M48 25l6-22 3 21m-8-16h12M91 15L54 4l-32 25M98 22l8-20 3 19M99 7h16m-13 4h9M51 17h11m36-1h17M28 30h112M2 31v-6m166 8v-9m-3 0h3M107 3l31 26'],
 bb:['M0 31h169l-8 8H7zM15 31l2-4h10l2 4m4 0v-6h10v6m77 0v-6h10v6m4 0v-4h11v4M42 31v-5h6v-6h5V9h4v9h6v5h6V13h9v8h3v-3h6v-6h10v9h5v-7h4v-4h7v5h3v10h3v6','M5 27h15m0-2h15m93 0h21m-5 2h14M55 20V3m-7 8h15m45 10V2M98 8h21m-21 9h20M21 28L56 4l36 11 17-12 39 27M46 27h73m-96 2h121M2 31v-6m165 6V21'],
 bb2:['M1 32h135l33-3-8 10H10zM38 32v-5h9v-4h11v-7h5v5h7v-6h10v7h5V12h10v10h4v-5h4V9h2V5h3v4h4v5h2v7h3v6h5v5m1 0v-8h10v8m1 0v-6h10v6M20 32v-5h10v5','M4 27h17M130 24h17m-5 2h17M61 18V4m-8 7h17m37 1V1m-9 9h18M50 25L61 5l44 4 38 17M44 29h102M0 32V21m168 8v-6'],
 ca:['M1 32h167l-5 6H8zM14 33v-5h9v5m10 0v-6h7v6m91 0v-6h8v6m-87 0v-8h7v-5h4v-4h3v4h4v6h7V15h9v12h8V14h8v8h5v-7h8v4h4v7h5v7z','M4 28h13m3-2h14m103 1h16M65 23V5m-6 7h13m39 10V3m-7 8h15M34 26L65 6l45-2 29 24M1 32v-9m166 7V18M29 30h122'],
 dd:['M2 33h55l12-4h99l-7 8H9zM21 33v-5h8v5m18 0v-6h9v6m4-1v-6h6v-3h4v3h5V15h7v9h11V12h7v10h5v-4h6v-4h3v4h5v8h4v4m6 0v-6h9v6','M5 28h16m12-1h15m88-3h13M68 26V10m-5 8h11m37 1V3m-7 10h14M70 13l41-9 19 21M8 31h55m15-4h43M164 29v-9']
};
function badge(id){
  const path = id==='coop'?
    '<path d="M20 16l9 4-2 4 24 27-3 3-26-25-4 3-4-9zM53 16l-9 4 2 4-24 27 3 3 26-25 4 3 4-9z"/><path d="M36 19l5 7 9 1-7 6 2 9-9-5-9 5 2-9-7-6 9-1z" stroke="#164a50" stroke-width="2"/>':
    id==='asym'?
      '<g transform="rotate(-23 36 36)"><path d="M16 27h25l-5 5H19zM23 26v-5h5v-4h2v4h4v5zM13 41h16l-4 4H16zM18 38h5v3h-5z"/><path d="M25 47h35l-6 6H32zM34 46v-4h4v-3h5v-6h2v6h6v3h4v4z"/><path d="M15 35h11m19-6h12m-8-4h7" fill="none" stroke="currentColor" stroke-width="1.4"/></g>':
      '<path fill-rule="evenodd" d="M36 11l7 17 17 8-17 7-7 18-7-18-17-7 17-8zm0 16-9 9 9 9 9-9z"/>';
  const chain=Array.from({length:18},(_,i)=>`<rect x="32.4" y="2.2" width="8.2" height="4.7" rx="2.3" transform="rotate(${20*i} 36 36)"/>`).join('');
  return `<symbol id="em-${id}" viewBox="0 0 72 72"><circle cx="36" cy="36" r="32" fill="#060e19" stroke="url(#metal)" stroke-width="2"/><circle cx="36" cy="36" r="28" fill="url(#${id})" stroke="url(#metal)" stroke-width="1.7"/><path fill="#fff" opacity=".07" d="M12 39Q36 9 62 28L55 17 38 8 22 12 11 22Z"/><g fill="none" stroke="url(#chain)" stroke-width="2">${chain}</g><g fill="url(#metal)" color="#e6e2c9">${path}</g></symbol>`;
}
function definitions(){
 const symbols=Object.entries(profiles).map(([k,[hull,rig]])=>
 `<symbol id="ship-${k}" viewBox="0 0 170 40"><path fill="currentColor" d="${hull}"/><path d="M4 32H165M24 29h117M51 26h57m9 3v-6m-45 6v-9m-5 9V16m26 6v7m19-6v5m-11-10h12M32 29v4m8-6v5m12-13h7m-11 4h13m44-11h10m-72 18h38m32-3h24" stroke="currentColor" stroke-width="1" fill="none"/>
 <path d="M16 30h3v2h-3zm124 0h6v2h-6zm10 1h4v2h-4zM44 28h3v4h-3zm39-5h4v3h-4zM35 31h5v2h-5zm81-7h2v4h-2zM21 27h2v4h-2zm57-2h12v5H78zm-31 3h10v3H47z" fill="currentColor"/>
 <path stroke="currentColor" stroke-width=".82" d="${rig}" fill="none"/></symbol>`).join('');
 const banners=Object.entries(flags).map(([k,f])=>
  `<symbol id="flag-${k}" viewBox="0 0 120 75"><g clip-path="url(#silkClip)"><g transform="translate(-2,2) skewY(-3)">${f}</g><rect width="120" height="75" fill="url(#silk)"/><rect width="120" height="75" fill="url(#flagShade)"/></g></symbol>`).join('');
 return `<svg class="defs" xmlns="http://www.w3.org/2000/svg" aria-hidden="true"><defs>
 <linearGradient id="metal" x1="0" y1="0" x2=".35" y2="1"><stop stop-color="#fbfcfd"/><stop offset=".25" stop-color="#b3bac0"/><stop offset=".4" stop-color="#fcf3d0"/><stop offset=".68" stop-color="#d1c8a9"/><stop offset="1" stop-color="#847761"/></linearGradient>
 <linearGradient id="chain" x2=".15" y2="1"><stop stop-color="#e3dcc6"/><stop offset=".38" stop-color="#574e44"/><stop offset=".69" stop-color="#c4aa7d"/><stop offset="1" stop-color="#6c654e"/></linearGradient>
 <radialGradient id="asym" cy=".34"><stop stop-color="#9967c7"/><stop offset="1" stop-color="#42246a"/></radialGradient>
 <radialGradient id="coop" cy=".34"><stop stop-color="#3b9c93"/><stop offset="1" stop-color="#0b4549"/></radialGradient>
 <radialGradient id="ops" cy=".34"><stop stop-color="#477db4"/><stop offset="1" stop-color="#163d67"/></radialGradient>
 <pattern id="usStars" patternUnits="userSpaceOnUse" width="11" height="9"><path fill="white" d="M3 .2l.5 1.7h2l-1.5 1 .5 1.7L3 3.6l-1.5 1 .5-1.7-1.5-1h2zM8 4l1 2h2l-2 1 .5 1.7-1.5-1-1.5 1L7 7 5 6h2z"/></pattern>
 <clipPath id="silkClip"><path d="M-1 1C22 0 36 13 63 7S96 -1 124 7L119 69C87 58 71 75 48 70S24 67 -1 69Z"/></clipPath>
 <linearGradient id="silk" x1="0" x2="1" y1=".28" y2=".43">
  <stop stop-color="#030617" stop-opacity=".32"/><stop offset=".09" stop-color="white" stop-opacity=".08"/>
  <stop offset=".18" stop-color="#080e25" stop-opacity=".45"/><stop offset=".31" stop-color="white" stop-opacity=".11"/>
  <stop offset=".41" stop-color="#010624" stop-opacity=".27"/><stop offset=".53" stop-color="black" stop-opacity=".45"/>
  <stop offset=".65" stop-color="white" stop-opacity=".16"/><stop offset=".77" stop-color="#050a19" stop-opacity=".66"/>
  <stop offset=".9" stop-color="white" stop-opacity=".03"/><stop offset="1" stop-color="#050a1d" stop-opacity=".33"/>
 </linearGradient>
 <linearGradient id="flagShade" x2="0" y2="1"><stop stop-color="#192344" stop-opacity=".06"/><stop offset=".45" stop-color="#051426" stop-opacity=".12"/><stop offset="1" stop-color="#040c17" stop-opacity=".94"/></linearGradient>
 ${['asym','coop','ops'].map(badge).join('')}${banners}${symbols}
 </defs></svg>`;
}
function insignia(s){
 if(s.id==='any')return icon('shuffle',20,'any-mark');
 const stripes={bb:2,bb2:2,sch:2,ca:1,dd:0}[s.hull];
 const cuts=['M9 -1L1 11','M15 -1L7 11'].slice(0,stripes).map(d=>`<path d="${d}" stroke="#14283b" stroke-width="2"/>`).join('');
 return `<svg viewBox="0 0 23 11" aria-hidden="true"><path fill="currentColor" d="M1 1h15l6 4.5-6 4.5H1Z"/>${cuts}</svg><b>${['','','','','','V','VI','VII','VIII','IX','X','★'][s.tier]}</b>`;
}
function shipFace(ship,count){
 let any=ship.id==='any';
 return `<span class="flag">${use('flag-'+ship.nation,'0 0 120 75')}</span>
 <span class="rank">${insignia(ship)}</span>
 <span class="hull">${any?use('ship-bb','0 0 170 40'):use('ship-'+ship.hull,'0 0 170 40')}</span>
 <span class="ship-name">${ship.name}</span>
 <span class="times" ${count?'':'hidden'}><span>×</span><b>${count||''}</b></span>`;
}
root.FleetArt={icon,use,definitions,shipFace};
})(globalThis);
