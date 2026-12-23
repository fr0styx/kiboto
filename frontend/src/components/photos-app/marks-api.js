// The Photos viewer's marks of a photo (favourite and caption; with "Keep my edits in a file beside each
// photo" also stars, colour, title and keywords): GET/PUT /api/fs/photo/marks, which also says whether
// the person keeps their edits beside their photos (`keeps`) and where they go (`kept_in`).
import { api } from '../../api.js';

const where = (/** @type {string} */ path) => `/api/fs/photo/marks?path=${encodeURIComponent(path)}`;

/** @returns {Promise<any>} */
export const getMarks = (/** @type {string} */ path) => api.get(where(path));
/** The path goes in the address, the changed fields in the body. @returns {Promise<any>} */
export const putMarks = (/** @type {string} */ path, /** @type {any} */ change) => api.put(where(path), change);
