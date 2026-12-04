// The File Explorer's Type column in the reader's language (five-language sweep).
import { t } from '../i18n.js';

/** @param {{name: string, is_dir?: boolean}} file */
export function fileKind(file, isRemoteDir = false, isDiskDir = false) {
  if (file.is_dir) {
    if (isRemoteDir) return t('fm.kind_cloud_drive', 'Cloud drive');
    return isDiskDir ? t('fm.kind_disk_drive', 'Drive') : t('fm.kind_folder', 'Folder');
  }
  return file.name.includes('.') ? file.name.split('.').pop().toUpperCase() : t('fm.kind_file', 'File');
}

/** A folder's name as Files shows it: the Recycle Bin's own folder (".RecycleBin") in the
 * reader's language, every other name as it is. */
export function shownFolderName(name) {
  return name === '.RecycleBin' ? t('dock.recycle_bin', 'Recycle Bin') : name;
}

/** @type {Array<[RegExp, string, string]>} */
const KINDS = [
  [/^(jpe?g|png|webp|gif|bmp|tiff?|avif|heic|heif|dng|raw|cr2|nef|arw|svg|ico)$/, 'fmw.kind_photo', 'Picture'],
  [/^(mp4|m4v|mov|mkv|webm|avi|3gp|mts|m2ts|wmv|mpe?g)$/, 'fmw.kind_video', 'Video'],
  [/^(mp3|flac|wav|m4a|aac|ogg|opus|wma|aiff?)$/, 'fmw.kind_audio', 'Music or sound'],
  [/^pdf$/, 'fmw.kind_pdf', 'PDF document'],
  [/^(docx?|odt|rtf|pages)$/, 'fmw.kind_doc', 'Text document'],
  [/^(xlsx?|ods|csv|numbers)$/, 'fmw.kind_sheet', 'Spreadsheet'],
  [/^(pptx?|odp|key)$/, 'fmw.kind_slides', 'Presentation'],
  [/^(txt|md|log|nfo)$/, 'fmw.kind_text', 'Plain text'],
  [/^(zip|7z|rar|tar|gz|tgz|bz2|xz|zst)$/, 'fmw.kind_archive', 'Archive'],
  [/^(iso|img|dmg|vhdx?|qcow2|vmdk)$/, 'fmw.kind_disk_image', 'Disk image'],
  [/^(srt|vtt|ass|ssa|sub)$/, 'fmw.kind_subtitles', 'Subtitles'],
  [
    /^(js|mjs|ts|py|sh|json|ya?ml|toml|ini|conf|cfg|xml|html?|css|go|rs|c|h|cpp|java|php|rb|sql)$/,
    'fmw.kind_code',
    'Code or settings',
  ],
  [/^(ttf|otf|woff2?)$/, 'fmw.kind_font', 'Font'],
  [/^(exe|msi|deb|rpm|apk|appimage|pkg)$/, 'fmw.kind_program', 'Program'],
];

/**
 * What a file is, in a word or two of the reader's language ("PDF document", "Picture"); nothing
 * for a folder, whose icon says so already. The Type column said "Folder" on every folder and a
 * bare extension ("PDF") for files.
 * @param {{name: string, is_dir?: boolean}} file
 */
export function kindWord(file) {
  if (!file || file.is_dir) return '';
  const name = String(file.name || '');
  const dot = name.lastIndexOf('.');
  const ext = dot > 0 ? name.slice(dot + 1).toLowerCase() : '';
  if (!ext) return t('fm.kind_file', 'File');
  for (const [re, key, fallback] of KINDS) if (re.test(ext)) return t(key, fallback);
  return t('fmw.kind_ext', '{ext} file', { ext: ext.toUpperCase() });
}
