(() => {
  document.documentElement.classList.add('js-ready');

  const header = document.querySelector('.os-header');
  const menu = document.querySelector('.os-menu');
  const nav = document.querySelector('.os-nav');

  if (header && menu && nav) {
    menu.addEventListener('click', () => {
      const isOpen = header.classList.toggle('is-open');
      menu.setAttribute('aria-expanded', String(isOpen));
    });

    nav.addEventListener('click', (event) => {
      if (event.target.closest('a')) {
        header.classList.remove('is-open');
        menu.setAttribute('aria-expanded', 'false');
      }
    });
  }

  const revealItems = document.querySelectorAll('.reveal');
  if ('IntersectionObserver' in window) {
    const observer = new IntersectionObserver((entries, currentObserver) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          entry.target.classList.add('is-visible');
          currentObserver.unobserve(entry.target);
        }
      });
    }, { threshold: 0.12, rootMargin: '0px 0px -40px' });
    revealItems.forEach((item) => {
      const rect = item.getBoundingClientRect();
      if (rect.top < window.innerHeight && rect.bottom > 0) {
        item.classList.add('is-visible');
      } else {
        observer.observe(item);
      }
    });
  } else {
    revealItems.forEach((item) => item.classList.add('is-visible'));
  }

  const tiltTarget = document.querySelector('[data-tilt] .stage-window');
  const tiltContainer = document.querySelector('[data-tilt]');
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (tiltTarget && tiltContainer && !reduceMotion && window.matchMedia('(pointer: fine)').matches) {
    tiltContainer.addEventListener('pointermove', (event) => {
      const rect = tiltContainer.getBoundingClientRect();
      const x = (event.clientX - rect.left) / rect.width - 0.5;
      const y = (event.clientY - rect.top) / rect.height - 0.5;
      tiltTarget.style.transform = `rotateY(${x * -7 - 4}deg) rotateX(${y * 4 + 2}deg) translateZ(3px)`;
    });
    tiltContainer.addEventListener('pointerleave', () => {
      tiltTarget.style.transform = '';
    });
  }

  const demoDialog = document.getElementById('creation-demo-dialog');
  const demoTriggers = document.querySelectorAll('[data-demo], [data-work-demo]');
  if (demoDialog && demoTriggers.length) {
    const demoPanels = demoDialog.querySelectorAll('[data-demo-panel]');
    const demoTitle = demoDialog.querySelector('#demo-dialog-title');
    const demoKind = demoDialog.querySelector('#demo-dialog-kind');
    const demoDesc = demoDialog.querySelector('#demo-dialog-desc');
    const demoMeta = demoDialog.querySelector('#demo-dialog-meta');
    const demoClose = demoDialog.querySelector('.demo-dialog-close');
    const reportBody = demoDialog.querySelector('#demo-report-body');
    const demoContent = {
      image: {
        label: 'HYPERAGENT GENERATED · IMAGE',
        title: '生图 · 湖畔未来科研站',
        description: '从一段建筑概念描述出发，生成一幅兼具群山、湖泊、低碳建筑与清晨光影的完整场景，展现文生图在空间设计、材质表现与氛围营造上的完成度。',
        meta: 'HyperAgent 实际生成 · Google Gemini Image · 1376 × 768'
      },
      video: {
        label: 'HYPERAGENT GENERATED · VIDEO',
        title: '生视频 · 协作中的智能工作台',
        description: '十秒钟的电影感工作场景：团队成员围在项目桌旁讨论，悬浮画布把零散草图整理成故事板，再依次呈现创作波形、三维原型与完整成果。',
        meta: 'HyperAgent 实际生成 · 千问云 Wan 3.0 · 10 秒 · 720p'
      },
      speech: {
        label: 'HYPERAGENT GENERATED · SPEECH',
        title: '生语音 · 把灵感变成成果',
        description: '一段温暖、从容的单人旁白，由目标文案直接转成自然语音。',
        meta: 'HyperAgent 实际生成 · Seed-Audio · 约 19 秒'
      },
      podcast: {
        label: 'HYPERAGENT GENERATED · PODCAST',
        title: '播客 · 从灵感到作品',
        description: '围绕图片、视频、语音与播客如何从同一个想法生长展开的双人概念对谈。',
        meta: 'HyperAgent 实际生成 · Seed-Audio · 约 29 秒'
      },
      report: {
        label: 'HYPERAGENT GENERATED · MARKDOWN',
        title: '研究报告.md',
        description: 'HyperAgent 根据研究简报要求直接写入工作区的 Markdown 报告，可继续追问、审阅和修改。',
        meta: 'HyperAgent 实际生成 · Markdown · 企业智能体工作台趋势研究'
      },
      terminal: {
        label: 'HYPERAGENT WORKSPACE · TERMINAL',
        title: '本地终端',
        description: '用原生 HTML 还原的 HyperAgent 终端会话，展示 demo-workspace 内的报告、驾驶舱、画布源文件与矢量预览。',
        meta: 'HTML 终端会话 · 内容对应 HyperAgent 桌面终端实际输出'
      },
      canvas: {
        label: 'HYPERAGENT GENERATED · SVG CANVAS',
        title: '产品画布',
        description: 'HyperAgent 直接生成的 1600×900 原生矢量全景图，同时提供可继续编辑的标准 Excalidraw 源文件。',
        meta: '原生 SVG · 1600 × 900 · 配套可编辑 Excalidraw 源文件'
      },
      dashboard: {
        label: 'HYPERAGENT GENERATED · HTML',
        title: '可视化驾驶舱.html',
        description: 'HyperAgent 生成的原生单文件可交互驾驶舱，包含 KPI、趋势、分布、任务表与洞察；所有数据均为演示数据。',
        meta: '原生单文件 HTML · 离线可运行 · 可交互演示数据'
      }
    };
    let lastDemoTrigger = null;
    const stopDemoMedia = () => {
      demoDialog.querySelectorAll('audio, video').forEach((media) => {
        media.pause();
        try { media.currentTime = 0; } catch (_) {}
      });
    };
    const renderReport = () => {
      if (!reportBody || reportBody.dataset.rendered) return;
      const sourceNode = document.getElementById('demo-report-source');
      const source = sourceNode ? sourceNode.textContent : '';
      const escapeText = (value) => value.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
      const inline = (value) => escapeText(value).replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>').replace(/\x60([^\x60]+)\x60/g, '<code>$1</code>');
      const lines = source.replace(/\r/g, '').split('\n');
      const cells = (line) => line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((cell) => cell.trim());
      let html = '';
      let index = 0;
      while (index < lines.length) {
        const line = lines[index];
        if (!line.trim()) { index += 1; continue; }
        const heading = line.match(/^(#{1,3})\s+(.+)$/);
        if (heading) {
          const level = heading[1].length;
          html += '<h' + level + '>' + inline(heading[2]) + '</h' + level + '>';
          index += 1;
          continue;
        }
        if (/^\|/.test(line)) {
          const rows = [];
          while (index < lines.length && /^\|/.test(lines[index])) { rows.push(cells(lines[index])); index += 1; }
          let header = null;
          let bodyRows = rows;
          if (rows.length > 1 && rows[1].every((cell) => /^:?-{3,}:?$/.test(cell))) {
            header = rows[0];
            bodyRows = rows.slice(2);
          }
          html += '<div class="demo-report-table"><table>';
          if (header) html += '<thead><tr>' + header.map((cell) => '<th>' + inline(cell) + '</th>').join('') + '</tr></thead>';
          html += '<tbody>' + bodyRows.map((row) => '<tr>' + row.map((cell) => '<td>' + inline(cell) + '</td>').join('') + '</tr>').join('') + '</tbody></table></div>';
          continue;
        }
        if (/^[-*]\s+/.test(line)) {
          const items = [];
          while (index < lines.length && /^[-*]\s+/.test(lines[index])) { items.push(lines[index].replace(/^[-*]\s+/, '')); index += 1; }
          html += '<ul>' + items.map((item) => '<li>' + inline(item) + '</li>').join('') + '</ul>';
          continue;
        }
        if (/^\d+\.\s+/.test(line)) {
          const items = [];
          while (index < lines.length && /^\d+\.\s+/.test(lines[index])) { items.push(lines[index].replace(/^\d+\.\s+/, '')); index += 1; }
          html += '<ol>' + items.map((item) => '<li>' + inline(item) + '</li>').join('') + '</ol>';
          continue;
        }
        const paragraph = [line.trim()];
        index += 1;
        while (index < lines.length && lines[index].trim() && !/^(#{1,3})\s+/.test(lines[index]) && !/^\|/.test(lines[index]) && !/^[-*]\s+/.test(lines[index]) && !/^\d+\.\s+/.test(lines[index])) {
          paragraph.push(lines[index].trim());
          index += 1;
        }
        html += '<p>' + inline(paragraph.join(' ')) + '</p>';
      }
      reportBody.innerHTML = html;
      reportBody.dataset.rendered = 'true';
    };
    const openDemo = (key, trigger) => {
      const item = demoContent[key];
      if (!item) return;
      lastDemoTrigger = trigger;
      demoKind.textContent = item.label;
      demoTitle.textContent = item.title;
      demoDesc.textContent = item.description;
      demoMeta.textContent = item.meta;
      demoDialog.classList.toggle('demo-dialog-wide', key === 'dashboard');
      if (key === 'report') renderReport();
      demoPanels.forEach((panel) => {
        panel.hidden = panel.dataset.demoPanel !== key;
      });
      stopDemoMedia();
      if (typeof demoDialog.showModal === 'function') {
        demoDialog.showModal();
      } else {
        demoDialog.setAttribute('open', '');
      }
      document.documentElement.classList.add('demo-open');
      const media = key === 'video'
        ? demoDialog.querySelector('#demo-video')
        : key === 'speech'
          ? demoDialog.querySelector('#demo-speech')
          : key === 'podcast'
            ? demoDialog.querySelector('#demo-podcast')
            : null;
      if (media) {
        window.requestAnimationFrame(() => {
          const playAttempt = media.play();
          if (playAttempt && typeof playAttempt.catch === 'function') playAttempt.catch(() => {});
        });
      }
    };
    const closeDemo = () => {
      if (demoDialog.open && typeof demoDialog.close === 'function') {
        demoDialog.close();
      } else {
        demoDialog.removeAttribute('open');
        document.documentElement.classList.remove('demo-open');
        stopDemoMedia();
      }
    };
    demoTriggers.forEach((trigger) => {
      trigger.addEventListener('click', () => openDemo(trigger.dataset.demo || trigger.dataset.workDemo, trigger));
    });
    demoClose.addEventListener('click', closeDemo);
    demoDialog.addEventListener('click', (event) => {
      if (event.target === demoDialog) closeDemo();
    });
    demoDialog.addEventListener('close', () => {
      document.documentElement.classList.remove('demo-open');
      stopDemoMedia();
      if (lastDemoTrigger) lastDemoTrigger.focus();
    });
  }

})();
