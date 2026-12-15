// 首页 · 原稿纸扉页: what to do first on the left, the ledger of recent work and the shelf below
// it, and a live two-page specimen (original ↔ lettered by the local engine) on the right.
import { useState } from 'react';
import { Eyebrow } from '../components/Chrome';
import { Icon } from '../components/Icon';
import { InkSwitch } from '../components/InkSwitch';
import { LeafTabs } from '../components/LeafTabs';
import { assetUrl } from '../lib/api';
import type { RecentCard } from '../lib/types';
import { useWorkbench } from '../store';
import { SampleSpread } from './SampleSpread';
import { NewBookButton, ShelfList, ShelfProvider } from './Shelf';

const STEP_NAMES = ['导入', '找对白', '翻译', '校对', '导出'];

export function HomeView() {
  const wb = useWorkbench();
  const recentCount = wb.recent?.length ?? 0;
  const shelfCount = wb.shelf?.length ?? 0;

  return (
    <ShelfProvider>
    <div className="home">
      <section className="home-sheet" aria-label="开始">
        <div className="home-hero">
          <Eyebrow no="01" zh="目録" en="COLLECTION" ruled />
          <h1 className="display home-title">
            译好每一句，
            <br />
            嵌回每一格<span className="stop">。</span>
          </h1>
          <p className="home-lede">
            把漫画原图交给工作台：找对白、翻译、校对，再按原气泡嵌字导出。
            <br />
            工程只保存在这台电脑上，随时可以接着做。
          </p>

          <div className="home-actions">
            <button type="button" className="btn btn-primary" data-primary onClick={() => void wb.importImages()}>
              <Icon name="image" />
              导入图片…
              <span className="kbd">Ctrl I</span>
            </button>
            <button type="button" className="btn" onClick={() => void wb.importFolder()}>
              <Icon name="folder" />
              导入文件夹…
            </button>
            <button type="button" className="btn" onClick={() => void wb.chooseProject()}>
              <Icon name="folderOpen" />
              打开工程…
            </button>
          </div>

          <div className="home-minor">
            <span className="minor-item" title="复制截图或图片文件后，在窗口里按 Ctrl+V">
              <Icon name="clipboard" size={14} />
              粘贴截图 <kbd>Ctrl V</kbd>
            </span>
            <span className="minor-sep" />
            <button type="button" className="link" onClick={() => void wb.newProject()}>
              <Icon name="filePlus" size={14} />
              新建空工程 <kbd>Ctrl N</kbd>
            </button>
            <span className="minor-sep" />
            <button type="button" className="link" onClick={() => void wb.practice()}>
              <Icon name="bookOpen" size={14} />
              试用示例
            </button>
          </div>

          <div className="switch-row home-switch">
            <InkSwitch
              id="auto-find"
              checked={wb.prefs.autoFind}
              onChange={(next) => void wb.savePrefs({ autoFind: next })}
              label="导入后自动找对白"
            />
            <label htmlFor="auto-find">导入后自动找对白</label>
            <span className="hint">
              {wb.boot?.modelsAvailable === false ? '识别模型未下载，导入后会先跳过这一步' : '导入完成后直接开始识别'}
            </span>
          </div>
        </div>

        <div className="ledger">
          <div className="ledger-head">
            <LeafTabs<'recent' | 'shelf'>
              label="工程列表"
              variant="lg"
              value={wb.homeTab}
              onChange={(value) => wb.setHomeTab(value)}
              options={[
                { value: 'recent', label: <>最近打开 <span className="count">{String(recentCount).padStart(2, '0')}</span></> },
                { value: 'shelf', label: <>作品书架 <span className="count">{String(shelfCount).padStart(2, '0')}</span></> },
              ]}
            />
            {wb.homeTab === 'shelf' && <NewBookButton />}
            {wb.boot && wb.homeTab === 'recent' && (
              <button
                type="button"
                className="ledger-where"
                title={`打开工程文件夹：${wb.boot.folders.projects}`}
                onClick={() => void wb.reveal(wb.boot!.folders.projects)}
              >
                <Icon name="reveal" size={13} />
                <span>{shortFolder(wb.boot.folders.projects)}</span>
              </button>
            )}
          </div>
          <div className="ledger-body" role="region" aria-label={wb.homeTab === 'recent' ? '最近打开' : '作品书架'}>
            {wb.homeTab === 'recent' ? <RecentList /> : <ShelfList skeleton={<LedgerSkeleton />} />}
          </div>
        </div>
      </section>

      <SampleSpread />
    </div>
    </ShelfProvider>
  );
}

function shortFolder(path: string) {
  const parts = path.split(/[\\/]/).filter(Boolean);
  return parts.length > 2 ? `…\\${parts.slice(-2).join('\\')}` : path;
}

function RecentList() {
  const wb = useWorkbench();
  if (wb.recent === null) return <LedgerSkeleton />;
  if (!wb.recent.length) {
    return (
      <div className="ledger-empty">
        <p className="le-title">还没有打开过工程</p>
        <p>导入一章漫画开始；不确定怎么用，可以先
          <button type="button" className="link inline" onClick={() => void wb.practice()}>试用示例</button>
          ，五分钟走完一遍。</p>
      </div>
    );
  }
  return (
    <ol className="rows">
      {wb.recent.map((card, i) => (
        <RecentRow key={card.path} card={card} index={i} />
      ))}
    </ol>
  );
}

function RecentRow({ card, index }: { card: RecentCard; index: number }) {
  const wb = useWorkbench();
  const [broken, setBroken] = useState(false);
  const missing = !card.exists;
  const steps = card.stepsDone ?? [];
  const status = missing
    ? '文件已移动或删除'
    : card.error
      ? card.error
      : card.needsUpgrade
        ? '旧版工程，打开时自动升级'
        : card.task ?? '';

  return (
    <li className="row" data-missing={missing || undefined}>
      <button
        type="button"
        className="row-main"
        disabled={missing}
        title={missing ? `${card.path}\n文件已移动或删除` : card.path}
        onClick={() => void wb.openProject(card.path)}
      >
        <span className="row-no num">{String(index + 1).padStart(2, '0')}</span>
        <span className="row-thumb">
          {!missing && card.pages && !broken ? (
            <img src={assetUrl('/api/thumbnail', { path: card.path, w: 96 })} alt="" loading="lazy" onError={() => setBroken(true)} />
          ) : (
            <Icon name="pages" size={14} />
          )}
        </span>
        <span className="row-text">
          <span className="row-name">{card.name}</span>
          <span className="row-sub">
            {!missing && card.stepsDone && (
              <span className="mini-steps" aria-label={stepLabel(steps, card.currentStep)}>
                {STEP_NAMES.map((name, s) => (
                  <i key={name} data-state={s === card.currentStep ? 'current' : steps[s] ? 'done' : 'todo'} />
                ))}
              </span>
            )}
            <span className={`row-status ${missing || card.error ? 'warn' : ''}`}>{status}</span>
          </span>
        </span>
        <span className="row-meta">
          <span className="num">{card.pages ?? '—'}</span>
          <span className="unit">页</span>
        </span>
        <span className="row-time">{card.openedLabel}</span>
      </button>
      {!missing && (
        <button type="button" className="icon-btn row-reveal" title="在文件夹中显示" onClick={() => void wb.reveal(card.path)}>
          <Icon name="reveal" size={14} />
        </button>
      )}
    </li>
  );
}

function stepLabel(steps: boolean[], current: number | null) {
  const done = steps.filter(Boolean).length;
  return current === null ? '五步全部完成' : `已完成 ${done}/5，下一步：${STEP_NAMES[current]}`;
}

function LedgerSkeleton() {
  return (
    <ol className="rows" aria-busy="true">
      {[0, 1, 2].map((i) => (
        <li key={i} className="row skeleton">
          <span className="row-main">
            <span className="row-no num">{String(i + 1).padStart(2, '0')}</span>
            <span className="row-thumb" />
            <span className="row-text"><span className="sk-line" /><span className="sk-line short" /></span>
          </span>
        </li>
      ))}
    </ol>
  );
}
