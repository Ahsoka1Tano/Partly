// The budget API requires Telegram authorization even for group photos.
new MutationObserver(() => {
    for (const img of document.querySelectorAll('img[data-photo]')) {
        const path = img.dataset.photo;
        delete img.dataset.photo;
        if (!path.startsWith('/api/')) continue;
        fetch(path, { headers: { 'X-Telegram-Init-Data': tg.initData } })
            .then(r => {
                if (!r.ok) throw new Error();
                return r.blob();
            })
            .then(blob => {
                const url = URL.createObjectURL(blob);
                img.onload = img.onerror = () => URL.revokeObjectURL(url);
                img.src = url;
            })
            .catch(() => img.remove());
    }
}).observe(document.body, { childList: true, subtree: true });

async function openBudget() {
    const boot = document.getElementById('boot');
    const style = 'display:block;padding:14px 18px;margin:12px auto;border-radius:16px;'
        + 'background:#fff;color:#172256;font:inherit;text-decoration:none;max-width:330px;'
        + 'border:0;cursor:pointer;overflow-wrap:anywhere';
    if (!tg?.initData) {
        boot.innerHTML = '<b>Аиша · Общий бюджет</b>Откройте чат с Аишей и нажмите «Бюджет». '
            + 'В Telegram вы увидите свои группы, расходы и долги.'
            + '<a style="' + style + '" href="https://t.me/AISharedBudgetBot?start=budget">Открыть Аишу</a>'
            + '<a style="color:inherit" href="/">Перейти в Partly</a>';
        return;
    }
    const group = chatFromStartParam();
    if (group !== null) return start(group);
    const { chats } = await api('/api/chats');
    if (!chats.length) {
        boot.innerHTML = '<b>Познакомьтесь с Аишей</b>Напишите «Аиша имя Саша» со своим именем '
            + 'в чате с ботом или в группе, затем откройте бюджет ещё раз.';
        return;
    }
    if (chats.length === 1) return start(chats[0].chat_id);
    boot.innerHTML = '<b>Выберите бюджет</b>';
    for (const chat of chats) {
        const button = document.createElement('button');
        button.style.cssText = style;
        button.textContent = chat.title || (chat.chat_id > 0 ? 'Личный бюджет' : 'Группа ' + chat.chat_id);
        button.onclick = () => start(chat.chat_id);
        boot.append(button);
    }
}
openBudget().catch(() => {
    document.getElementById('boot').textContent = 'Не удалось загрузить бюджеты. Откройте Аишу заново из Telegram.';
});
