/* RD4-6: struct cJSON's layout as the buyer's header gives it, compiled with the buyer's flags. Prints one line per
 * field, "<name> <offset> <size>", then "SIZE <sizeof(cJSON)>"; the engine writes the glue's layout.rs from it and
 * refuses a layout whose field sizes are not the ones the glue reads (pointer, int, double). */
#include <stddef.h>
#include <stdio.h>
#include "cJSON.h"

#define F(f) printf("%s %zu %zu\n", #f, offsetof(cJSON, f), sizeof(((cJSON *)0)->f))
int main(void) {
    F(next); F(prev); F(child); F(type); F(valuestring); F(valueint); F(valuedouble); F(string);
    printf("SIZE %zu\n", sizeof(cJSON));
    printf("PTR %zu INT %zu DOUBLE %zu SIZE_T %zu\n", sizeof(void *), sizeof(int), sizeof(double), sizeof(size_t));
    printf("CONST %d %d %d %d %d %d %d %d %d %d %d %d\n", cJSON_Invalid, cJSON_False, cJSON_True, cJSON_NULL,
           cJSON_Number, cJSON_String, cJSON_Array, cJSON_Object, cJSON_Raw, cJSON_IsReference, cJSON_StringIsConst,
           CJSON_NESTING_LIMIT);
    return 0;
}
