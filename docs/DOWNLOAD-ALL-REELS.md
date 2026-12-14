# Download every reel of a profile

Logged-out visitors (and `yt-dlp`) only see a profile's latest ~12 reels. To get **all** of them, collect the reel links from your own logged-in Chrome tab with a one-line console script, then paste them into Reel Downloader. It takes 2–5 minutes per profile.

> The same guide, with copy buttons, is built into the Reel Downloader page.

### 1 · Start Reel Downloader
Double-click `reel-downloader/Open Reel Downloader.command`. Keep the Terminal window open; the app opens at <http://127.0.0.1:8765>.

### 2 · Open the profile's Reels tab
In a new Chrome tab go to `https://www.instagram.com/PROFILE_NAME/reels/`, press **⌘ R** so it starts at the top, and don't scroll.

### 3 · Open the Console
Press **⌘ ⌥ J**. The first time, Chrome may ask you to type `allow pasting`.

### 4 · Run the link collector
Paste this whole line and press **Enter**. The page scrolls by itself and counts `12 reels found… 24 reels found…` until it prints **DONE**. Don't touch the tab while it runs.

```js
(async()=>{const L=new Set();const g=()=>document.querySelectorAll('a[href*="/reel/"]').forEach(a=>{const c=a.href.split('/reel/')[1].split(/[/?#]/)[0];if(c)L.add('https://www.instagram.com/reel/'+c+'/')});let stuck=0,lastH=0,lastN=0;while(stuck<6){g();scrollBy(0,innerHeight*0.7);await new Promise(r=>setTimeout(r,1200));const atEnd=innerHeight+scrollY>=document.body.scrollHeight-5;if(atEnd&&document.body.scrollHeight===lastH&&L.size===lastN)stuck++;else stuck=0;lastH=document.body.scrollHeight;lastN=L.size;console.log(L.size+' reels found...')}g();window.reelLinks=[...L].join('\n');console.log('DONE: '+L.size+' reels. Now type:  copy(reelLinks)')})();
```

### 5 · Copy the links
```js
copy(reelLinks)
```
It prints `undefined`. That's normal: the links are now on your clipboard. (Type `reelLinks` to see them.)

### 6 · Download
Switch to the Reel Downloader tab, click the big box, press **⌘ V**, then click **Download all**.

---

**Tips**
- One profile at a time, with a few minutes between profiles.
- Big profiles (200+ reels) can be 1–3 GB, so check your free space.
- Reels you already downloaded are skipped automatically, so pasting the same list again only retries failures.
- If Instagram says *“Try again later”*, stop for a few hours.
