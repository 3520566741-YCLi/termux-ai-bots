/* Tidings · 「这类以后少推」
   R.less.open(item, onDone)  弹出「以后少推哪种？」：标的的例行消息 / 某类消息（本机认出，不花 DeepSeek）/ 来源 / 只这一条
   选了之后：这类消息打分降一档、不推送、日报里排后面；5 分的大事照推。toast 里可以马上撤销。
   R.less.openList()          设置里的「少推清单」：看每条挡掉了多少条，随时撤回。 */
'use strict';
(function (R) {
  const el = R.el;

  function radio(on) { return el('span.ls-radio' + (on ? '.on' : ''), { 'aria-hidden': 'true' }); }

  function open(item, onDone) {
    if (!item || item.id == null) return;
    R.haptic();
    const box = el('div.ls', el('div.ls-loading', el('span.spinner.show'), el('span', '正在看这条属于哪类…')));
    const okBtn = el('button.btn.primary.block.press', { type: 'button', disabled: true }, '确定');
    const sh = R.sheet({ title: '以后少推哪种？', body: box, foot: okBtn, className: 'ls-sheet' });
    let picked = null, opts = [];

    function render(res) {
      opts = (res && Array.isArray(res.options)) ? res.options : [];
      if (!opts.length) { R.clear(box, R.stateBlock({ title: '没找到可以少推的类别', text: '这条消息已经被清理了。' })); return; }
      picked = 0;
      const list = el('div.list.ls-list', { role: 'radiogroup', 'aria-label': '少推的范围' });
      const paint = () => Array.from(list.children).forEach((row, i) => {
        row.setAttribute('aria-checked', i === picked ? 'true' : 'false');
        row.replaceChild(radio(i === picked), row.firstChild);
      });
      opts.forEach((o, i) => list.append(el('button.row.press-row.ls-opt', {
        type: 'button', role: 'radio', 'aria-checked': i === 0 ? 'true' : 'false',
        onclick: () => { picked = i; R.haptic(); paint(); },
      }, radio(i === 0), el('div.grow', el('div.label.break', String(o.label || '')), o.hint ? el('div.sub.break', String(o.hint)) : null))));
      R.clear(box, list,
        el('p.section-f', res.protected
          ? '这条是 5 分大事，本身不会降级；选的规则对以后的同类小消息生效。'
          : '选了之后：这类消息打分降一档、不再推送、日报里排后面；5 分的大事照推。在「设置 → 少推清单」里随时撤回。'));
      okBtn.disabled = false;
    }

    function load() {
      R.clear(box, el('div.ls-loading', el('span.spinner.show'), el('span', '正在看这条属于哪类…')));
      R.api.lessOptions(item.id).then(render).catch(e => R.clear(box, R.errorBlock(e, load)));
    }
    okBtn.addEventListener('click', async () => {
      const o = opts[picked]; if (!o || okBtn.classList.contains('is-busy')) return;
      try {
        const r = await R.busy(okBtn, R.api.lessAdd({ kind: o.kind, value: o.value, label: o.label, item_id: item.id }));
        sh.close();
        const rule = r && r.rule;
        R.emit('less-changed', { item_id: item.id, kind: o.kind });
        onDone && onDone(o);
        R.toast(o.kind === 'item' ? '好，这条不再出现在快讯里' : '好，以后少推：' + o.label, 'ok', {
          action: '撤销',
          onAction: async () => {
            try {
              if (o.kind === 'item') await R.api.lessUndoItem(item.id);
              else if (rule && rule.id) await R.api.lessRemove(rule.id);
              R.emit('less-changed', { item_id: item.id, undo: true });
              R.toast('已撤销', 'ok');
            } catch (e) { R.toast(e.message || '没撤销成功，去设置里的少推清单撤回', 'err'); }
          },
        });
      } catch (e) { R.toast(e.message || '没设置上，请再试一次', 'err'); }
    });
    load();
  }

  function openList() {
    const box = el('div', R.skeletonCards(2));
    R.sheet({ title: '少推清单', body: box });
    const KIND = { ticker: '标的', topic: '类别', source: '来源' };
    function fill() {
      R.api.less().then(r => {
        const rules = (r && r.rules) || [];
        if (!rules.length) {
          R.clear(box, R.stateBlock({ icon: 'less', title: '还没有少推的规则', text: '在快讯详情里点「这类少推」，Tidings 以后就少推这一类。' }));
          return;
        }
        R.clear(box, el('div.list', rules.map(x => {
          const btn = el('button.btn.sm.press.ls-undo', { type: 'button', 'aria-label': '撤回：' + x.label }, '撤回');
          const row = el('div.row', el('div.grow',
            el('div.label.break', String(x.label || '')),
            el('div.sub', [KIND[x.kind] || '', '挡掉 ' + (x.hits || 0) + ' 条', x.last_hit ? '最近 ' + R.ago(x.last_hit) : ''].filter(Boolean).join(' · '))), btn);
          btn.addEventListener('click', async () => {
            try {
              await R.busy(btn, R.api.lessRemove(x.id));
              row.remove();
              R.emit('less-changed', { undo: true });
              R.toast('已撤回，被它降过分的消息恢复原分', 'ok');
              if (!box.querySelector('.row')) fill();
            } catch (e) { R.toast(e.message || '没撤回成功', 'err'); }
          });
          return row;
        })), el('p.section-f', '撤回后，被这条规则降过分的消息恢复原分；5 分的大事从来不受影响。'));
      }).catch(e => R.clear(box, R.errorBlock(e, fill)));
    }
    fill();
  }

  R.less = { open, openList };
})(window.R);
