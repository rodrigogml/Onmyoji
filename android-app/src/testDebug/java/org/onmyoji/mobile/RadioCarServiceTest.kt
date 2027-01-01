package org.onmyoji.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class RadioCarServiceTest {
    @Test fun projectsOnlyTitlesAndCallMetadata() {
        val item = JSONObject().put("id", "A".repeat(24)).put("updated_at", 15.25)
            .put("title", "  Título\nseguro  ").put("preview", "não mostrar").put("text", "oculto")
            .put("pinned", true)
        val projected = requireNotNull(CarChat.from(item))
        assertEquals("Título seguro", projected.title)
        assertTrue(projected.pinned)
        assertEquals(15250L, projected.updated)
        assertFalse(projected.toString().contains("oculto"))
        assertFalse(projected.toString().contains("não mostrar"))
        assertNull(CarChat.from(item.put("sync_pending", true)))
        assertNull(CarChat.from(item.put("sync_pending", false).put("archived", true)))
    }

    @Test fun projectsAndSpecialistsDoNotCarryOverStaleOptions() {
        val selected = CarDraft()
        val id = "p".repeat(24)
        val local = JSONObject().put("specialist_project_id", id).put("specialist_id", "reviewer")
            .put("name", "Revisor").put("works", JSONArray().put(JSONObject().put("work_id", "review")))
        assertThrows(IllegalArgumentException::class.java) { selected.specialist(local) }
        selected.project(JSONObject().put("id", id).put("name", "Primeiro").put("model", "modelo"))
        assertEquals("modelo", selected.projectModel)
        selected.model("alternativo")
        selected.select("reasoning_effort", "high")
        selected.select("service_tier", "default")
        selected.specialist(local)
        selected.select("work_id", selected.works.single().getString("work_id"))
        selected.select("learning_mode", "manual")
        selected.skills.add("s".repeat(24))
        selected.planning = true
        val snapshot = selected.snapshot()
        selected.project(null)
        assertEquals(setOf("planning"), selected.snapshot().keys().asSequence().toSet())
        assertTrue(selected.works.isEmpty())
        assertTrue(selected.skills.isEmpty())
        val turn = VoiceTurn(byteArrayOf(0)).apply { attachment = "a".repeat(24) }
        val creation = turn.creation(snapshot)
        assertEquals("alternativo", creation.getString("model"))
        assertEquals("manual", creation.getString("learning_mode"))
        assertFalse(creation.has("specialist_id"))
        val message = turn.message(snapshot, "v".repeat(24))
        assertEquals("reviewer", message.getString("specialist_id"))
        assertEquals(id, message.getString("specialist_project_id"))
        assertEquals("review", message.getString("work_id"))
        assertEquals("s".repeat(24), message.getJSONArray("skill_ids").getString(0))
        assertTrue(message.getBoolean("planning"))
        assertEquals("radio", message.getString("reply_mode"))
        assertEquals("", message.getString("text"))
    }

    @Test fun coversOneHundredChatsAndReservesLastTemplateForConfirmation() {
        for (limit in 6..20) {
            fun countItems(count: Int, level: Int): Int {
                assertTrue(level <= 4)
                val size = pageSize(count, limit, level)
                if (size == count) return count
                val pages = (1..count).chunked(size)
                assertTrue(pages.size <= limit)
                return pages.sumOf { countItems(it.size, level + 1) }
            }
            assertEquals(100, countItems(100, 2))
            assertEquals(limit * limit, countItems(limit * limit, 3))
            assertEquals(1, pageSize(limit + 1, limit, 4))
        }
    }
}
