import unittest
 
import ip_diagnostics as diag
 
 
class CleanErrorTests(unittest.TestCase):
    def test_clixml_message_is_extracted(self):
        raw = ('#< CLIXML\r\n<Objs><Obj S="progress"><AV>Preparing modules for first use.</AV></Obj>'
               '<S S="Error">Expected exactly one active Cloudflare WARP adapter, found 0_x000D__x000A_</S>'
               '<S S="Error">At line:6 char:27_x000D__x000A_</S></Objs>')
        self.assertEqual(diag.clean_error(raw), "Expected exactly one active Cloudflare WARP adapter, found 0")
 
    def test_plain_text_passes_through(self):
        self.assertEqual(diag.clean_error("  boom \n"), "boom")
 
    def test_unreadable_clixml(self):
        self.assertIn("unreadable", diag.clean_error("#< CLIXML <Objs></Objs>"))
 
 
if __name__ == "__main__":
    unittest.main()