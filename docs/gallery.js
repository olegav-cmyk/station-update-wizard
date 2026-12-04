"use strict";
const viewer=document.getElementById("viewer"),picture=document.getElementById("viewer-image"),caption=document.getElementById("viewer-title");
for(const button of document.querySelectorAll("[data-image]"))button.addEventListener("click",()=>{picture.src=button.dataset.image;picture.alt=button.dataset.caption;caption.textContent=button.dataset.caption;viewer.showModal()});
document.getElementById("viewer-close").addEventListener("click",()=>viewer.close());
viewer.addEventListener("click",event=>{if(event.target===viewer){const box=viewer.getBoundingClientRect();if(event.clientX<box.left||event.clientX>box.right||event.clientY<box.top||event.clientY>box.bottom)viewer.close()}});
viewer.addEventListener("close",()=>{picture.removeAttribute("src");picture.alt=""});
