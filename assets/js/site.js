// 四個網頁共用的小工具

// 把文字裡的特殊符號轉掉，內容打什麼就顯示什麼
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

// 讀取資料檔。後面加上時間，瀏覽器才會每次都拿最新的
const loadJson = file => fetch(`${file}?v=${Date.now()}`).then(res => {
    if (!res.ok) throw new Error(res.status);
    return res.json();
});

// links 裡的圖片直接顯示，其他（PDF、網址）顯示成連結
const isImage = l => /^assets\/.+\.(jpe?g|png|webp)$/i.test(l.url);

const imagesHtml = links => (links || []).filter(isImage).map(l =>
    `<a class="post-img" href="${esc(l.url)}" target="_blank" rel="noopener"><img src="${esc(l.url)}" alt="${esc(l.name)}"></a>`).join('');

const linksHtml = (links, wrap, cls) => {
    const items = (links || []).filter(l => !isImage(l)).map(l =>
        `<a href="${esc(l.url)}" target="_blank" rel="noopener"${cls ? ` class="${cls}"` : ''}>${esc(l.name)}${cls ? ' ➔' : ''}</a>`).join('');
    return items && `<div class="${wrap}">${items}</div>`;
};
